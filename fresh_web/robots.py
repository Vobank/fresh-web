"""robots.txt policy for page reads (search APIs are not crawled and are not checked).

Matching follows RFC 9309 and is implemented here rather than with :mod:`urllib.robotparser`, whose
behaviour differs between Python versions (3.9 has no ``*``/``$`` wildcards and uses first-match):

* the group whose user-agent equals our product token (case-insensitive) applies, all such groups
  merged; otherwise the ``*`` groups; otherwise everything is allowed
* the longest matching rule wins; an Allow wins a tie with a Disallow
* ``*`` matches any sequence, a trailing ``$`` anchors the end; matching is linear (no regex backtracking)
* percent-encoding is normalised on both sides; ``/robots.txt`` itself is always allowed
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from .cache import DiskCache

if TYPE_CHECKING:  # pragma: no cover
    from .fetcher import Fetcher

log = logging.getLogger("fresh_web.robots")

AGENT_TOKEN = "fresh-web"
_TTL = 6 * 3600
_MAX_RULES = 10000
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_NON_ASCII = re.compile(r"[^\x00-\x7f]+")

Rule = Tuple[bool, str]  # (allow, normalised pattern)


def _normalise(path: str) -> str:
    """RFC 9309 2.2.2: non-ASCII is percent-encoded, escapes of unreserved characters are decoded."""
    path = _NON_ASCII.sub(lambda m: quote(m.group(0), safe="", errors="replace"), path)

    def unescape(m: "re.Match[str]") -> str:
        ch = chr(int(m.group(1), 16))
        return ch if ch in _UNRESERVED else "%" + m.group(1).upper()

    return _ESCAPE.sub(unescape, path)


def _matches(pattern: str, path: str) -> bool:
    """Glob match of a robots.txt path pattern ('*' wildcard, optional trailing '$') at the start of *path*."""
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    parts = pattern.split("*")
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    if len(parts) == 1:
        return pos == len(path) if anchored else True
    for segment in parts[1:-1]:  # leftmost placement of each segment is always optimal
        found = path.find(segment, pos)
        if found < 0:
            return False
        pos = found + len(segment)
    last = parts[-1]
    if anchored:
        return len(path) - len(last) >= pos and path.endswith(last)
    return path.find(last, pos) >= 0


def _agent_token(value: str) -> str:
    value = value.strip().lower()
    return value if value == "*" else re.split(r"[/\s]", value, maxsplit=1)[0]


class RobotsRules:
    """Parsed robots.txt: groups of rules keyed by user-agent token."""

    def __init__(self, groups: Optional[Dict[str, List[Rule]]] = None, allow_all: bool = False) -> None:
        self.groups: Dict[str, List[Rule]] = groups or {}
        self.allow_all = allow_all

    @classmethod
    def parse(cls, text: str) -> "RobotsRules":
        groups: Dict[str, List[Rule]] = {}
        agents: List[str] = []
        rules: List[Rule] = []
        in_rules = False
        count = 0

        def flush() -> None:
            for agent in agents:
                groups.setdefault(agent, []).extend(rules)

        for raw in text.lstrip("\ufeff").splitlines():
            line = raw.split("#", 1)[0].strip()
            key, sep, value = line.partition(":")
            if not sep:
                continue
            key, value = key.strip().lower(), value.strip()
            if key == "user-agent":
                if in_rules:  # a user-agent line after rules starts a new group
                    flush()
                    agents, rules, in_rules = [], [], False
                agents.append(_agent_token(value))
            elif key in ("allow", "disallow"):
                if not agents:
                    continue  # rules before any user-agent line belong to no group
                in_rules = True
                if value and count < _MAX_RULES:  # an empty Disallow means "nothing is disallowed"
                    rules.append((key == "allow", _normalise(value)))
                    count += 1
            # other records (sitemap, crawl-delay, ...) neither belong to nor end a group
        flush()
        return cls(groups)

    def rules_for(self, agent: str) -> List[Rule]:
        token = _agent_token(agent)
        if token in self.groups:
            return self.groups[token]
        return self.groups.get("*", [])

    def can_fetch(self, agent: str, url: str) -> bool:
        if self.allow_all:
            return True
        try:
            parts = urlsplit(url)
        except ValueError:
            return True
        path = _normalise((parts.path or "/") + ("?" + parts.query if parts.query else ""))
        if path == "/robots.txt":
            return True
        best_len, allowed = -1, True
        for allow, pattern in self.rules_for(agent):
            if len(pattern) < best_len or (len(pattern) == best_len and not allow):
                continue
            if _matches(pattern, path):
                best_len, allowed = len(pattern), allow
        return allowed


def build_parser(text: Optional[str]) -> RobotsRules:
    """Parse robots.txt text. ``None`` means "no usable robots.txt" -> allow all."""
    if text is None:
        return RobotsRules(allow_all=True)
    return RobotsRules.parse(text)


class RobotsPolicy:
    """Fetches and caches robots.txt per origin.

    Policy (RFC 9309 with one documented deviation): 2xx -> rules apply; 4xx -> allow all;
    5xx / network failure -> allow (a user-initiated read should not fail because a
    robots.txt server hiccupped; RFC 9309 asks crawlers to assume complete disallow there).
    """

    def __init__(self, cache: DiskCache, enabled: bool = True) -> None:
        self.cache = cache
        self.enabled = enabled
        self.fetcher: Optional["Fetcher"] = None
        self._mem: Dict[str, Tuple[float, RobotsRules]] = {}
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

    def _parser(self, origin: str, max_wait: float) -> RobotsRules:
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
            return resp.body.decode("utf-8-sig", errors="replace")
        return None
