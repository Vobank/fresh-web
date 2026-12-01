"""Shared types for search backends."""

from __future__ import annotations

import functools
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import quote

from ..domains import DomainScope
from ..fetcher import FetchError, Fetcher, Response
from ..sanitize import clean, collapse_ws
from ..urls import canonical

_SPACE = re.compile(r"\s")


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    date: Optional[datetime] = None
    source: str = ""  # publisher / site name if known
    backend: str = ""
    rank: int = 0  # 1-based position within its backend
    extra: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Every field comes from a third party (search API, feed, cache file) and ends up in the
        # agent's context: strip invisible/bidi/tag characters here, for every backend at once,
        # and keep each value on one line so it cannot fake extra result lines.
        self.title = _one_line(self.title)
        self.snippet = _one_line(self.snippet)
        self.source = _one_line(self.source)
        self.url = _no_space(self.url)
        for key, value in list(self.extra.items()):
            if isinstance(value, str):
                self.extra[key] = _no_space(value) if key.endswith(("url", "discussion")) else _one_line(value)


def _one_line(value: Any) -> str:
    return collapse_ws(clean(value if isinstance(value, str) else str(value or "")))


def _no_space(value: Any) -> str:
    """URLs: clean, then percent-encode inner whitespace so the value stays one token."""
    text = clean(value if isinstance(value, str) else str(value or "")).strip()
    return _SPACE.sub(lambda m: quote(m.group(0)), text)


class BackendError(Exception):
    """A backend failed in a way worth reporting (blocked, bad response, ...)."""


class BlockedError(BackendError):
    """The engine refused us (bot challenge, HTTP 403/429): asking again soon only prolongs the block, so
    the engine's circuit breaker cools the backend down instead of calling it on every search."""


class PartialResults(list):
    """Results of a backend that answered only part of what it was asked (some of several site-scoped
    queries failed or ran out of time). ``note`` says which; the engine reports it and does not cache it, or
    caches it briefly when ``cache_short`` (the main query answered, only an extra one is missing). ``blocked``
    is the reason when one of the requests met a block: the engine's circuit breaker rests the backend."""

    def __init__(self, items=(), note: str = "", blocked: str = "", cache_short: bool = False) -> None:
        super().__init__(items)
        self.note = note
        self.blocked = blocked
        self.cache_short = cache_short


def merge_by_rank(lists: Sequence[List[SearchResult]], limit: int) -> List[SearchResult]:
    """Several result lists of one backend merged rank by rank (the first list first at each rank), a URL that
    is already listed skipped, ranks renumbered."""
    merged: List[SearchResult] = []
    seen: set = set()
    for i in range(max((len(x) for x in lists), default=0)):
        for x in lists:
            if i < len(x) and canonical(x[i].url) not in seen:
                seen.add(canonical(x[i].url))
                merged.append(x[i])
    for i, r in enumerate(merged, 1):
        r.rank = i
    return merged[:limit]


class Backend:
    """Base class. Subclasses set ``name`` and implement :meth:`search`.

    ``native_freshness`` is True when the backend filters by date server-side, so
    undated results from it can still be trusted to respect the freshness window.
    """

    name = "base"
    native_freshness = False
    weight = 1.0
    # How the engine understands site: operators (see DomainScope.queries): "" not at all (results are
    # only post-filtered), "single" site:/-site: with one site per query, "or" also (site:a OR site:b).
    site_operators = ""
    # Fallback backends run in tiers (lowest first), a later tier only while the answer is still thin.
    fallback_tier = 0
    # A general web engine: when one fails, the fallback tier runs even if other backends returned enough.
    general = False
    # Several site-scoped queries (see search_scoped) return what they have after this many seconds, inside
    # the engine's 15-second deadline per backend, which would otherwise drop them all as "timed out".
    scoped_deadline = 12.5

    def __init__(self, fetcher: Fetcher, region: str = "en-US") -> None:
        self.fetcher = fetcher
        self.region = region
        # Set when nobody waits for this backend's answer any more (its deadline passed): a backend that
        # tries several endpoints in turn stops before the next one.
        self.cancel = threading.Event()

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:  # pragma: no cover
        raise NotImplementedError

    def search_scoped(self, query: str, freshness: str, limit: int, scope: DomainScope) -> List[SearchResult]:
        """search() with the domain scope written into the query where the engine supports it. Several
        queries (one per included site) are merged by rank; the engine post-filters every result anyway."""
        queries = scope.queries(query, self.site_operators)
        if len(queries) == 1:
            return self.search(queries[0], freshness, limit)
        return self._run_in_turn([functools.partial(self.search, q, freshness, limit) for q in queries], limit,
                                 "site queries")

    def _run_in_turn(self, calls: Sequence[Callable[[], List[SearchResult]]], limit: int,
                     what: str) -> List[SearchResult]:
        """Run several searches of this backend one after another and merge their results by rank (the first
        call's result first at each rank, a URL already listed is skipped). What finished within
        ``scoped_deadline`` is returned; when some calls failed or ran out of time, as PartialResults whose note
        names *what* ("site queries")."""
        per_query: List[List[SearchResult]] = []
        errors: List[str] = []
        blocks: List[str] = []
        stop = self.cancel

        def run() -> None:
            # One after another, as a person would type them (an engine without an API may take parallel
            # queries for a bot); a worker thread so that the results so far can be returned in time.
            for call in calls:
                if stop.is_set():
                    return
                try:
                    per_query.append(call())
                except (BackendError, FetchError) as exc:
                    errors.append(str(exc))
                    if isinstance(exc, BlockedError):
                        blocks.append(str(exc))
                except Exception as exc:  # a parsing bug must not hide the other queries' results
                    errors.append(f"internal error: {type(exc).__name__}")

        worker = threading.Thread(target=run, name=f"fw-{self.name}-turns", daemon=True)
        worker.start()
        worker.join(self.scoped_deadline)
        finished, failures = list(per_query), list(errors)  # a late query must not change them any more
        unanswered = len(calls) - len(finished) - len(failures)
        if unanswered:  # out of time: keep what the finished queries returned
            stop.set()
            failures.append("timed out")
        if not finished:
            raise (BlockedError if blocks and len(blocks) == len(failures) else BackendError)(
                "; ".join(dict.fromkeys(failures)))
        merged = merge_by_rank(finished, limit)
        if len(finished) == len(calls):
            return merged
        reasons = list(dict.fromkeys(failures[:len(failures) - 1] if unanswered else failures))  # what failed said
        how = "failed or timed out" if reasons and unanswered else ("failed" if reasons else "timed out")
        why = f": {'; '.join(reasons)}" if reasons else ""  # not "timed out: timed out"
        return PartialResults(merged, f"{len(calls) - len(finished)} of {len(calls)} {what} "
                                              f"{how}{why}; results are incomplete")

    # helpers -----------------------------------------------------------------
    def _get(self, url: str, **kwargs: Any) -> Response:
        resp = self.fetcher.request(url, timeout=kwargs.pop("timeout", 12.0), **kwargs)
        if resp.status == 429:
            raise BlockedError("rate limited (HTTP 429)")
        if resp.status in (401, 403):
            raise BlockedError(f"access denied (HTTP {resp.status})")
        if not resp.ok():
            raise BackendError(f"HTTP {resp.status}")
        return resp

    def _json(self, url: str, **kwargs: Any) -> Any:
        resp = self._get(url, **kwargs)
        try:
            return json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            raise BackendError("response is not JSON (the API may have changed)") from None


__all__ = ["Backend", "BackendError", "BlockedError", "FetchError", "PartialResults", "SearchResult", "merge_by_rank"]
