"""Per-backend circuit breaker: after a bot challenge or HTTP 403/429 a backend rests before it is asked again.

Asking an engine that has just served a challenge only prolongs the block, so the engine skips a cooling backend
without a request. The first block rests 10 minutes, every further one doubles that, up to an hour; a success
clears it. The state lives in the cache directory (namespace ``health``), so server processes that run side by
side share it; without a cache directory it is kept in memory for this process.
"""

from __future__ import annotations

import math
import threading
import time
from datetime import datetime
from typing import Callable, Dict, Optional

from ..cache import DiskCache

BASE_COOLDOWN = 600.0
MAX_COOLDOWN = 3600.0
_NS = "health"
_KEEP = 7 * 86400.0


MAX_FAILS = 10
_STALE = 86400.0  # a block older than this does not count towards the next cooldown


def cooldown_for(fails: int) -> float:
    return min(BASE_COOLDOWN * 2 ** min(max(0, fails - 1), MAX_FAILS), MAX_COOLDOWN)


class BackendHealth:
    def __init__(self, cache: Optional[DiskCache] = None, clock: Callable[[], float] = time.time) -> None:
        self.cache = cache
        self.clock = clock
        self._mem: Dict[str, dict] = {}
        # Backends answer on parallel threads (and research runs several searches at once): two blocks recorded
        # together must both count, so the read-modify-write below holds a lock. Processes sharing the cache
        # directory are not locked against each other; at worst one of two simultaneous blocks is counted.
        self._lock = threading.Lock()

    def state(self, name: str) -> Optional[dict]:
        """``{"fails", "until", "reason"}`` of a backend that has been blocked and not answered since."""
        rec = self.cache.get(_NS, name, _KEEP) if self.cache is not None else None
        if not isinstance(rec, dict):
            rec = self._mem.get(name)
        if not isinstance(rec, dict) or not rec.get("fails"):
            return None
        try:
            fails, until = min(int(rec["fails"]), MAX_FAILS + 1), float(rec.get("until", 0))
        except (TypeError, ValueError, OverflowError):
            return None
        now = self.clock()
        if not math.isfinite(until):
            until = 0.0  # Infinity / NaN in a damaged or hostile file: not a reason to rest for ever
        until = min(until, now + MAX_COOLDOWN)  # a clock that was set back, or a huge value: at most an hour
        return {"fails": fails, "until": until, "reason": str(rec.get("reason", ""))[:200], "stale": until < now - _STALE}

    def cooling(self, name: str) -> Optional[dict]:
        """The state while the backend is resting (``until`` is in the future), else None."""
        st = self.state(name)
        return st if st and st["until"] > self.clock() else None

    def record_block(self, name: str, reason: str) -> None:
        with self._lock:
            st = self.state(name)
            fails = (0 if st is None or st["stale"] else st["fails"]) + 1
            self._store(name, {"fails": fails, "until": self.clock() + cooldown_for(fails), "reason": reason[:200]})

    def record_success(self, name: str) -> None:
        if self.state(name) is not None:  # nothing is written on the common path
            with self._lock:
                self._store(name, {"fails": 0, "until": 0, "reason": ""})

    def _store(self, name: str, rec: dict) -> None:
        self._mem[name] = rec
        if self.cache is not None:
            self.cache.set(_NS, name, rec)


def clock_label(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def describe(state: Optional[dict], now: Optional[float] = None) -> str:
    if state is None:
        return "ok"
    if state["until"] <= (time.time() if now is None else now):
        return "ok (was blocked earlier; will be asked again)"
    return f"cooling until {clock_label(state['until'])} local time (after {state['reason']})"
