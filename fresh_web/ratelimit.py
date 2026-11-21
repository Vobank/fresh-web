"""Polite per-host pacing: at most one request start per host every *interval* seconds."""

from __future__ import annotations

import threading
import time
from typing import Callable, Dict


class HostRateLimiter:
    def __init__(
        self,
        interval: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = max(0.0, interval)
        self._clock = clock
        self._sleep = sleep
        self._next: Dict[str, float] = {}
        self._lock = threading.Lock()

    def acquire(self, host: str, max_wait: float) -> bool:
        """Reserve a slot for *host*; wait for it. Returns False if the wait exceeds *max_wait*."""
        if self.interval <= 0:
            return True
        host = host.lower()
        with self._lock:
            now = self._clock()
            slot = max(now, self._next.get(host, 0.0))
            wait = slot - now
            if wait > max_wait:
                return False
            self._next[host] = slot + self.interval
            if len(self._next) > 4096:  # bound memory on long sessions
                cutoff = now - 60
                self._next = {h: t for h, t in self._next.items() if t > cutoff}
        if wait > 0:
            self._sleep(wait)
        return True
