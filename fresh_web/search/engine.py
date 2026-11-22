"""Run backends in parallel, merge, de-duplicate and rank (freshness-aware)."""

from __future__ import annotations

import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from ..cache import DiskCache
from ..config import Config
from ..dates import FRESHNESS_DAYS, parse_date
from ..domains import NO_SCOPE, DomainScope
from ..fetcher import FetchError, Fetcher
from ..sanitize import clean, collapse_ws
from ..urls import canonical
from .base import Backend, BackendError, SearchResult
from .ddg import DuckDuckGo
from .hn import HackerNews
from .keyed import Brave, SearXNG, Tavily
from .news import BingNews, GoogleNews
from .wikipedia import Wikipedia, lang_for_query

log = logging.getLogger("fresh_web.search")

KINDS = ("web", "news", "tech")
FRESHNESS = ("any", "day", "week", "month", "year")
_ENCYCLOPEDIC = re.compile(
    r"^\s*(what|who|where)\s+(is|are|was|were)\b|^\s*(history|definition|meaning)\s+of\b|^\s*define\b|\bwikipedia\b",
    re.IGNORECASE,
)
_RRF_K = 8.0
_BACKEND_DEADLINE = 15.0


@dataclass
class SearchOutcome:
    query: str
    kind: str
    freshness: str
    results: List[SearchResult]
    succeeded: Dict[str, int] = field(default_factory=dict)  # backend -> result count
    failed: Dict[str, str] = field(default_factory=dict)  # backend -> reason
    dropped_stale: int = 0
    cached: bool = False
    include_domains: Tuple[str, ...] = ()
    exclude_domains: Tuple[str, ...] = ()
    dropped_domain: int = 0  # results removed for being outside the domain scope


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()[:90]


class SearchEngine:
    def __init__(self, config: Config, fetcher: Fetcher, cache: DiskCache, private_fetcher: Optional[Fetcher] = None) -> None:
        self.config = config
        self.fetcher = fetcher
        self.cache = cache
        self.private_fetcher = private_fetcher or fetcher

    # -- backend selection -------------------------------------------------------
    def backends_for(self, kind: str, freshness: str, query: str,
                     scope: DomainScope = NO_SCOPE) -> Tuple[List[Backend], List[Backend]]:
        """Return (primary, fallback) backends for a query."""
        c = self.config
        f, region = self.fetcher, c.region
        primary: List[Backend] = []
        fallback: List[Backend] = []
        news = kind == "news"
        if kind in ("web", "tech"):
            primary.append(DuckDuckGo(f, region))
        if kind == "tech":
            primary.append(HackerNews(f, region))
        if news:
            primary += [BingNews(f, region), GoogleNews(f, region)]
        if kind == "web" and freshness in ("day", "week"):
            bn = BingNews(f, region)
            bn.weight = 0.7
            primary.append(bn)  # dated results for "what happened recently" web queries
        if c.brave_api_key:
            primary.append(Brave(f, region, c.brave_api_key, news=news))
        if c.tavily_api_key:
            primary.append(Tavily(f, region, c.tavily_api_key, news=news))
        if c.searxng_url:
            primary.append(SearXNG(self.private_fetcher, region, c.searxng_url, news=news))
        if kind == "web" and freshness in ("any", "year"):
            wiki = Wikipedia(f, region, c.wiki_lang)
            wiki_allowed = scope.allows_host(f"{lang_for_query(query, wiki.lang)}.wikipedia.org")
            if wiki_allowed:  # skipped when the domain scope would drop all of its results
                encyclopedic = _ENCYCLOPEDIC.search(query) or bool(scope.effective)  # include_domains names it
                (primary if encyclopedic else fallback).append(wiki)
        primary = [b for b in primary if c.backend_enabled(b.name)]
        fallback = [b for b in fallback if c.backend_enabled(b.name)]
        return primary, fallback

    # -- public API ----------------------------------------------------------------
    def search(self, query: str, kind: str = "web", freshness: str = "any", max_results: int = 8,
               include_domains: Sequence[str] = (), exclude_domains: Sequence[str] = ()) -> SearchOutcome:
        query = " ".join(query.split())[:400]
        if not query:
            raise ValueError("query must not be empty")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if freshness not in FRESHNESS:
            raise ValueError(f"freshness must be one of {', '.join(FRESHNESS)}")
        max_results = max(1, min(int(max_results), 25))
        scope = DomainScope.of(include_domains, exclude_domains)
        key = f"{kind}|{freshness}|{max_results}|{self.config.region}|{query.lower()}"
        if scope.active:
            # Sorted: the same scope in another order is the same search.
            key += f"|+{','.join(sorted(scope.include))}|-{','.join(sorted(scope.exclude))}"
        if scope.impossible:  # every included domain is excluded as well: no request can return anything
            return SearchOutcome(query, kind, freshness, [], include_domains=scope.include, exclude_domains=scope.exclude)
        ttl = self.config.search_ttl if freshness != "day" else min(self.config.search_ttl, 300)
        hit = self.cache.get("search", key, ttl)
        if isinstance(hit, dict):
            try:
                outcome = _outcome_from_dict(hit)
                outcome.cached = True
                return outcome
            except (KeyError, TypeError, ValueError):
                pass

        primary, fallback = self.backends_for(kind, freshness, query, scope)
        if not primary and not fallback:
            if scope.active and self.backends_for(kind, freshness, query)[0]:
                raise ValueError("no backend for this kind can return results inside the domain scope")
            raise ValueError("all backends for this kind are disabled by FRESH_WEB_BACKENDS/FRESH_WEB_DISABLE_BACKENDS")
        per_backend = 25 if scope.active else max(max_results, 10)  # room for the post-filter
        partial: Dict[str, str] = {}
        raw, ok, failed = self._run(primary, query, freshness, per_backend, scope, partial)
        if fallback and sum(1 for r in raw if scope.allows(r)) < 3:
            more, ok2, failed2 = self._run(fallback, query, freshness, per_backend, scope, partial)
            raw += more
            ok.update(ok2)
            failed.update(failed2)
        failed.update(partial)  # a backend that answered only some of its site queries is listed under both
        results, dropped = rank(raw, freshness, kind, {b.name: b for b in primary + fallback})
        # Always post-filtered: engines may ignore or loosely apply site: operators.
        results, dropped_domain = scope.filter(results)
        outcome = SearchOutcome(query, kind, freshness, results[:max_results], ok, failed, dropped,
                                include_domains=scope.include, exclude_domains=scope.exclude, dropped_domain=dropped_domain)
        if ok and not partial:  # an incomplete answer is not kept: the next call asks again
            self.cache.set("search", key, _outcome_to_dict(outcome))
        return outcome

    def _run(self, backends: Sequence[Backend], query: str, freshness: str, limit: int, scope: DomainScope = NO_SCOPE,
             partial: Optional[Dict[str, str]] = None):
        raw: List[SearchResult] = []
        ok: Dict[str, int] = {}
        failed: Dict[str, str] = {}
        if not backends:
            return raw, ok, failed
        pool = ThreadPoolExecutor(max_workers=len(backends), thread_name_prefix="fw-search")
        try:
            futures = {(pool.submit(b.search_scoped, query, freshness, limit, scope) if scope.active
                        else pool.submit(b.search, query, freshness, limit)): b for b in backends}
            done, pending = wait(futures, timeout=_BACKEND_DEADLINE)
            for fut in done:
                b = futures[fut]
                try:
                    items = fut.result()
                except (BackendError, FetchError) as exc:
                    failed[b.name] = collapse_ws(clean(str(exc)))[:200]  # printed outside the envelope
                    continue
                except Exception as exc:  # a parsing bug in one backend must not sink the others
                    log.exception("backend %s crashed", b.name)
                    failed[b.name] = f"internal error: {type(exc).__name__}"
                    continue
                note = getattr(items, "note", "")
                if note and partial is not None:
                    partial[b.name] = collapse_ws(clean(note))[:300]
                for item in items:
                    item.backend = b.name
                raw.extend(items)
                ok[b.name] = len(items)
            for fut in pending:
                futures[fut].cancel.set()  # nobody waits for it any more: no further endpoint or site query
                failed[futures[fut].name] = "timed out"
        finally:
            pool.shutdown(wait=False)
        return raw, ok, failed


def rank(
    raw: List[SearchResult],
    freshness: str,
    kind: str,
    backends: Dict[str, Backend],
    now: Optional[datetime] = None,
) -> Tuple[List[SearchResult], int]:
    """Merge duplicates (by canonical URL and, for news, by title) and score with RRF + recency."""
    now = now or datetime.now(timezone.utc)
    window_days = FRESHNESS_DAYS.get(freshness)
    merged: Dict[str, SearchResult] = {}
    scores: Dict[str, float] = {}
    votes: Dict[str, set] = {}
    title_index: Dict[str, str] = {}
    # Direct links first so a Google News redirect merges into the publisher URL, not vice versa.
    ordered = sorted(raw, key=lambda r: bool(r.extra.get("redirect")))
    for r in ordered:
        key = canonical(r.url)
        tkey = _norm_title(r.title)
        if key not in merged and tkey and len(tkey) > 20 and tkey in title_index:
            key = title_index[tkey]
        backend = backends.get(r.backend)
        weight = backend.weight if backend else 1.0
        contribution = weight / (_RRF_K + max(1, r.rank))
        if key in merged:
            cur = merged[key]
            if r.date and not cur.date:
                cur.date = r.date
            if len(r.snippet) > len(cur.snippet):
                cur.snippet = r.snippet
            if cur.extra.get("redirect") and not r.extra.get("redirect"):
                cur.url, cur.extra = r.url, dict(r.extra)
            if not cur.source and r.source:
                cur.source = r.source
            if r.backend not in votes[key]:
                votes[key].add(r.backend)
                scores[key] += contribution
            continue
        merged[key] = SearchResult(r.title, r.url, r.snippet, r.date, r.source, r.backend, r.rank, dict(r.extra))
        scores[key] = contribution
        votes[key] = {r.backend}
        if tkey and len(tkey) > 20:
            title_index.setdefault(tkey, key)

    dropped = 0
    final: List[Tuple[float, SearchResult]] = []
    for key, r in merged.items():
        score = scores[key]
        is_edit_date = bool(r.extra.get("date_is_last_edit"))
        trusted_native = any(backends[b].native_freshness for b in votes[key] if b in backends)
        if window_days:
            if r.date and not is_edit_date:
                age_days = (now - r.date).total_seconds() / 86400
                if age_days > window_days * 1.5 + 0.5:
                    dropped += 1
                    continue
                score *= 1.0 + 0.6 * math.exp(-max(0.0, age_days) / window_days)
            elif not trusted_native:
                score *= 0.8
        elif kind == "news" and r.date:
            age_days = (now - r.date).total_seconds() / 86400
            score *= 1.0 + 0.5 * math.exp(-max(0.0, age_days) / 7.0)
        if len(votes[key]) > 1:
            score *= 1.0 + 0.15 * (len(votes[key]) - 1)
        r.extra["backends"] = sorted(votes[key])
        final.append((score, r))
    final.sort(key=lambda pair: pair[0], reverse=True)
    return [r for _, r in final], dropped


def _outcome_to_dict(o: SearchOutcome) -> dict:
    return {
        "query": o.query, "kind": o.kind, "freshness": o.freshness, "succeeded": o.succeeded,
        "failed": o.failed, "dropped": o.dropped_stale, "t": time.time(),
        "include": list(o.include_domains), "exclude": list(o.exclude_domains), "dropped_domain": o.dropped_domain,
        "results": [
            {"title": r.title, "url": r.url, "snippet": r.snippet, "date": r.date.isoformat() if r.date else None,
             "source": r.source, "backend": r.backend, "rank": r.rank, "extra": r.extra}
            for r in o.results
        ],
    }


def _outcome_from_dict(d: dict) -> SearchOutcome:
    results = [
        SearchResult(x["title"], x["url"], x.get("snippet", ""), parse_date(x.get("date")), x.get("source", ""),
                     x.get("backend", ""), int(x.get("rank", 0)), dict(x.get("extra") or {}))
        for x in d["results"]
    ]
    return SearchOutcome(d["query"], d["kind"], d["freshness"], results, dict(d["succeeded"]), dict(d["failed"]),
                         int(d.get("dropped", 0)), include_domains=tuple(d.get("include") or ()),
                         exclude_domains=tuple(d.get("exclude") or ()), dropped_domain=int(d.get("dropped_domain", 0)))
