"""robots.txt policy for page reads (search APIs are not crawled and are not checked)."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Dict, Optional, Tuple
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from .cache import DiskCache

if TYPE_CHECKING:  # pragma: no cover
    from .fetcher import Fetcher

log = logging.getLogger("fresh_web.robots")

AGENT_TOKEN = "fresh-web"
_TTL = 6 * 3600


def build_parser(text: Optional[str]) -> RobotFileParser:
    """Parse robots.txt text. ``None`` means "no usable robots.txt" -> allow all."""
    parser = RobotFileParser()
    if text is None:
        parser.parse([])
        parser.allow_all = True  # type: ignore[attr-defined]
    else:
        parser.parse(text.splitlines())
    return parser


class RobotsPolicy:
    """Fetches and caches robots.txt per origin.

    Policy (RFC 9309 with one documented deviation): 2xx -> rules apply; 4xx -> allow all;
    5xx / network failure -> allow (a user-initiated read should not fail because a
    robots.txt server hiccupped; see docs/adr/0005-robots.md).
    """

    def __init__(self, cache: DiskCache, enabled: bool = True) -> None:
        self.cache = cache
        self.enabled = enabled
        self.fetcher: Optional["Fetcher"] = None
        self._mem: Dict[str, Tuple[float, RobotFileParser]] = {}
        self._lock = threading.Lock()

    def check(self, url: str, max_wait: float) -> Optional[str]:
        """Return None if *url* may be fetched, or a human-readable reason if not."""
        if not self.enabled or self.fetcher is None:
            return None
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}".lower()
        parser = self._parser(origin, max_wait)
        if parser.can_fetch(AGENT_TOKEN, url):
            return None
        return (
            f"robots.txt at {origin} disallows automated reading of this URL "
            "(the operator can set FRESH_WEB_ROBOTS=ignore)"
        )

    def _parser(self, origin: str, max_wait: float) -> RobotFileParser:
        now = time.time()
        with self._lock:
            hit = self._mem.get(origin)
            if hit and now - hit[0] < _TTL:
                return hit[1]
        cached = self.cache.get("robots", origin, _TTL)
        if isinstance(cached, dict) and "text" in cached:
            parser = build_parser(cached["text"])
        else:
            text = self._download(origin, max_wait)
            parser = build_parser(text)
            self.cache.set("robots", origin, {"text": text})
        with self._lock:
            self._mem[origin] = (now, parser)
            if len(self._mem) > 1024:
                self._mem.pop(next(iter(self._mem)))
        return parser

    def _download(self, origin: str, max_wait: float) -> Optional[str]:
        from .fetcher import FetchError  # local import avoids a cycle

        assert self.fetcher is not None
        try:
            resp = self.fetcher.get(
                origin + "/robots.txt",
                check_robots=False,
                pace=False,  # one robots.txt per origin per 6h; don't delay the real request
                max_bytes=500_000,
                timeout=min(8.0, max(1.0, max_wait)),
                headers={"Accept": "text/plain,*/*;q=0.5"},
            )
        except FetchError as exc:
            log.info("robots.txt for %s unavailable (%s): allowing", origin, exc)
            return None
        if resp.ok() and "html" not in resp.content_type:
            return resp.body.decode("utf-8", errors="replace")
        return None
