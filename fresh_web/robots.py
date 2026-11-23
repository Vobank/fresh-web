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
import weakref
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urlsplit

from .cache import DiskCache

if TYPE_CHECKING:  # pragma: no cover
    from .fetcher import Fetcher

log = logging.getLogger("fresh_web.robots")

AGENT_TOKEN = "fresh-web"
_TTL = 6 * 3600
_UNREACHABLE_TTL = 120  # robots.txt answered 5xx or timed out: refuse that origin, ask again after 2 minutes
_ROBOTS_TIMEOUT = 8.0  # seconds one robots.txt download may take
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


class _Unreachable(Exception):
    """robots.txt answered with a 5xx status, or did not answer within the full robots timeout."""


class _OutOfScope(Exception):
    """robots.txt redirects to a host the request's scope excludes: it was not asked for."""


def _duration(seconds: float) -> str:
    seconds = max(1, int(seconds + 0.999))
    if seconds < 90:
        return f"{seconds} s"
    return f"{(seconds + 30) // 60} min"


class RobotsPolicy:
    """Fetches and caches robots.txt per origin.

    Policy (RFC 9309 2.3.1): 2xx -> its rules apply; 4xx (or an HTML page instead of robots.txt) ->
    allow all; 5xx, or no answer within the full robots timeout -> "unreachable": assume complete
    disallow for that origin, but remember it only for two minutes (in memory, not on disk), so a
    robots.txt server hiccup does not lock the site out for the six hours a real robots.txt is cached.

    A DNS, connection or TLS failure is not a robots.txt answer: it is raised as the page's own
    error (the page lives on the same host), and nothing is remembered. A timeout on a robots.txt
    request that only had the rest of a page's budget is likewise the page's timeout, not remembered.
    """

    def __init__(self, cache: DiskCache, enabled: bool = True) -> None:
        self.cache = cache
        self.enabled = enabled
        self.fetcher: Optional["Fetcher"] = None
        self._mem: Dict[str, Tuple[float, float, Optional[RobotsRules], str]] = {}  # origin -> (at, ttl, rules, why)
        # Origins whose robots.txt redirects out of a request's scope, by that scope check (one per research
        # call): remembered while the call's check lives, so its other pages on the host do not ask again.
        self._out_of_scope: "weakref.WeakKeyDictionary[Callable[[str], Optional[str]], Set[str]]" = \
            weakref.WeakKeyDictionary()
        self._lock = threading.Lock()

    def check(self, url: str, max_wait: float,
              url_check: Optional[Callable[[str], Optional[str]]] = None) -> Optional[str]:
        """Return None if *url* may be fetched, or a human-readable reason if not. *url_check* (the request's
        domain scope) is asked about every redirect hop of the robots.txt request before it is contacted.

        Raises the robots.txt request's FetchError when the host cannot be reached at all.
        """
        if not self.enabled or self.fetcher is None:
            return None
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}".lower()
        if (parts.path or "/") == "/robots.txt":
            return None
        try:
            parser, why, left = self._parser(origin, max_wait, url_check)
        except _OutOfScope:
            # Not followed, and not taken as "no robots.txt" either: the host's rules are unknown, so the host is
            # skipped for this research call (review #30); a request without that scope still reads it.
            return f"robots.txt redirected outside the domain scope: {origin} is skipped for this research call"
        if parser is None:
            return (
                f"robots.txt at {origin} could not be fetched ({why}); RFC 9309 says to treat the whole site as "
                f"disallowed until it can be, so this host is skipped for another {_duration(left)} "
                "(the operator can set FRESH_WEB_ROBOTS=ignore)"
            )
        if parser.can_fetch(AGENT_TOKEN, url):
            return None
        return (
            f"robots.txt at {origin} disallows automated reading of this URL "
            "(the operator can set FRESH_WEB_ROBOTS=ignore)"
        )

    def _parser(self, origin: str, max_wait: float,
                url_check: Optional[Callable[[str], Optional[str]]] = None) -> Tuple[Optional[RobotsRules], str, float]:
        """The origin's rules, or (None, reason, seconds left) while its robots.txt is unreachable. A robots.txt
        that redirects out of the request's scope is not followed and raises _OutOfScope, also for the later
        requests with the same *url_check* (one research call): a request without that scope still reads it."""
        now = time.time()
        with self._lock:
            hit = self._mem.get(origin)
            if hit and now - hit[0] < hit[1]:
                return hit[2], hit[3], hit[1] - (now - hit[0])
            if url_check is not None and origin in self._scope_misses(url_check):
                raise _OutOfScope()
        cached = self.cache.get("robots", origin, _TTL)
        ttl, why = float(_TTL), ""
        parser: Optional[RobotsRules]
        if isinstance(cached, dict) and "text" in cached:
            parser = build_parser(cached["text"])
        else:
            try:
                text = self._download(origin, max_wait, url_check)
            except _OutOfScope:
                with self._lock:
                    try:
                        self._out_of_scope.setdefault(url_check, set()).add(origin)
                    except TypeError:  # a check that cannot be weakly referenced is not remembered
                        pass
                raise
            except _Unreachable as exc:
                parser, ttl, why = None, float(_UNREACHABLE_TTL), str(exc)
            else:
                parser = build_parser(text)
                self.cache.set("robots", origin, {"text": text})
        with self._lock:
            self._mem[origin] = (now, ttl, parser, why)
            if len(self._mem) > 1024:
                self._mem.pop(next(iter(self._mem)))
        return parser, why, ttl

    def _scope_misses(self, url_check: Callable[[str], Optional[str]]) -> Set[str]:
        try:
            return self._out_of_scope.get(url_check, set())
        except TypeError:
            return set()

    def _download(self, origin: str, max_wait: float,
                  url_check: Optional[Callable[[str], Optional[str]]] = None) -> Optional[str]:
        """robots.txt text; None when there is none (4xx: allow all); _Unreachable for 5xx or a full timeout.

        DNS, connection and TLS failures, and a timeout cut short by the page's budget, are raised as
        the FetchError itself.
        """
        from .fetcher import FetchError  # local import avoids a cycle

        assert self.fetcher is not None
        timeout = min(_ROBOTS_TIMEOUT, max(1.0, max_wait))
        try:
            resp = self.fetcher.get(
                origin + "/robots.txt",
                check_robots=False,
                pace=False,  # one robots.txt per origin per 6h; don't delay the real request
                max_bytes=500_000,
                timeout=timeout,
                headers={"Accept": "text/plain,*/*;q=0.5"},
                **({"url_check": url_check} if url_check is not None else {}),
            )
        except FetchError as exc:
            if exc.kind == "scope":
                log.info("robots.txt for %s redirects out of the request's scope (%s): not followed", origin, exc)
                raise _OutOfScope() from None
            if exc.kind == "timeout" and timeout >= _ROBOTS_TIMEOUT:
                log.info("robots.txt for %s timed out after %.0fs: disallowing for now", origin, timeout)
                raise _Unreachable(f"no answer within {timeout:.0f} s") from None
            if exc.kind == "timeout":
                raise FetchError("timeout", f"robots.txt at {origin} did not answer within the {timeout:.1f} s "
                                            "left of this request's time budget") from None
            if exc.kind in ("network", "tls"):
                raise  # the page is on the same host: report the real failure, remember nothing
            log.info("robots.txt for %s unavailable (%s): allowing", origin, exc)
            return None  # e.g. too many redirects or a private address: "unavailable" in RFC 9309 terms
        if resp.status >= 500:
            raise _Unreachable(f"HTTP {resp.status}")
        if resp.ok() and "html" not in resp.content_type:
            return resp.body.decode("utf-8-sig", errors="replace")
        return None
