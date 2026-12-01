"""Optional backends that need a key or a self-hosted instance: Brave, Tavily, SearXNG."""

from __future__ import annotations

import json
from typing import Any, Dict, List
from urllib.parse import urlencode

from ..dates import parse_date
from ..domains import NO_SCOPE, DomainScope
from ..feeds import strip_tags
from ..sanitize import truncate
from ..urls import host_of, is_http_url
from .base import Backend, BackendError, SearchResult

_BRAVE_FRESH = {"day": "pd", "week": "pw", "month": "pm", "year": "py"}
_SEARX_RANGE = {"day": "day", "week": "week", "month": "month", "year": "year"}


class Brave(Backend):
    name = "brave"
    native_freshness = True
    site_operators = "or"
    weight = 1.2

    def __init__(self, fetcher, region: str, api_key: str, news: bool = False) -> None:
        super().__init__(fetcher, region)
        self.api_key = api_key
        self.news = news
        if news:
            self.name = "brave-news"

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        params = {"q": query, "count": str(min(limit, 20))}
        if freshness in _BRAVE_FRESH:
            params["freshness"] = _BRAVE_FRESH[freshness]
        path = "news/search" if self.news else "web/search"
        data = self._json(
            f"https://api.search.brave.com/res/v1/{path}?" + urlencode(params),
            headers={"Accept": "application/json", "X-Subscription-Token": self.api_key},
        )
        items: Any = data.get("results") if self.news else (data.get("web") or {}).get("results")
        if not isinstance(items, list):
            raise BackendError("unexpected response shape")
        results: List[SearchResult] = []
        for item in items:
            url = str(item.get("url") or "")
            if not is_http_url(url):
                continue
            date = parse_date(item.get("page_age")) or parse_date(item.get("age"))
            source = ((item.get("meta_url") or {}).get("hostname") or "") if isinstance(item.get("meta_url"), dict) else ""
            results.append(
                SearchResult(
                    title=strip_tags(str(item.get("title") or "")), url=url,
                    snippet=truncate(strip_tags(str(item.get("description") or "")), 300), date=date,
                    source=source or host_of(url), backend=self.name, rank=len(results) + 1,
                )
            )
        return results[:limit]


class Tavily(Backend):
    name = "tavily"
    native_freshness = True
    weight = 1.1

    def __init__(self, fetcher, region: str, api_key: str, news: bool = False) -> None:
        super().__init__(fetcher, region)
        self.api_key = api_key
        self.news = news
        self.scope = NO_SCOPE

    def search_scoped(self, query: str, freshness: str, limit: int, scope: DomainScope) -> List[SearchResult]:
        self.scope = scope  # Tavily takes the domains as API parameters, not query operators
        return self.search(query, freshness, limit)

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        payload: Dict[str, Any] = {"query": query, "max_results": min(limit, 20), "topic": "news" if self.news else "general"}
        if freshness in _SEARX_RANGE:
            payload["time_range"] = freshness
        if self.scope.effective:
            payload["include_domains"] = list(self.scope.effective)
        if self.scope.exclude:
            payload["exclude_domains"] = list(self.scope.exclude)
        data = self._json(
            "https://api.tavily.com/search",
            method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}", "Accept": "application/json"},
        )
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BackendError("unexpected response shape")
        results: List[SearchResult] = []
        for item in items:
            url = str(item.get("url") or "")
            if not is_http_url(url):
                continue
            results.append(
                SearchResult(
                    title=strip_tags(str(item.get("title") or "")), url=url,
                    snippet=truncate(strip_tags(str(item.get("content") or "")), 300),
                    date=parse_date(item.get("published_date")), source=host_of(url),
                    backend=self.name, rank=len(results) + 1,
                )
            )
        return results


class SearXNG(Backend):
    name = "searxng"
    native_freshness = True

    def __init__(self, fetcher, region: str, base_url: str, news: bool = False) -> None:
        super().__init__(fetcher, region)
        self.base_url = base_url.rstrip("/")
        self.news = news

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        params = {"q": query, "format": "json", "language": "all" if self.region.lower() == "wt-wt" else self.region}
        if self.news:
            params["categories"] = "news"
        if freshness in _SEARX_RANGE:
            params["time_range"] = _SEARX_RANGE[freshness]
        data = self._json(f"{self.base_url}/search?" + urlencode(params), headers={"Accept": "application/json"})
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BackendError("unexpected response shape (is format=json enabled on the instance?)")
        results: List[SearchResult] = []
        for item in items:
            url = str(item.get("url") or "")
            if not is_http_url(url):
                continue
            results.append(
                SearchResult(
                    title=strip_tags(str(item.get("title") or "")), url=url,
                    snippet=truncate(strip_tags(str(item.get("content") or "")), 300),
                    date=parse_date(item.get("publishedDate")), source=host_of(url),
                    backend=self.name, rank=len(results) + 1,
                )
            )
        return results[:limit]
