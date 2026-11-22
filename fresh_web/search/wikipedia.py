"""Wikipedia full-text search API (encyclopedic fallback)."""

from __future__ import annotations

import re
from typing import List
from urllib.parse import quote, urlencode

from ..dates import parse_date
from ..feeds import strip_tags
from ..sanitize import clean, collapse_ws, truncate
from .base import Backend, BackendError, SearchResult


class Wikipedia(Backend):
    name = "wikipedia"
    weight = 0.6

    def __init__(self, fetcher, region: str = "en-US", lang: str = "en") -> None:
        super().__init__(fetcher, region)
        self.lang = lang if re.fullmatch(r"[a-z]{2,3}(-[a-z]+)?", lang or "") else "en"

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        params = {
            "action": "query", "list": "search", "srsearch": query, "format": "json",
            "srlimit": str(min(limit, 10)), "srprop": "snippet|timestamp", "utf8": "1",
        }
        data = self._json(f"https://{self.lang}.wikipedia.org/w/api.php?" + urlencode(params))
        try:
            hits = data["query"]["search"]
        except (KeyError, TypeError):
            raise BackendError("unexpected response shape") from None
        results: List[SearchResult] = []
        for hit in hits:
            title = collapse_ws(clean(str(hit.get("title") or "")))
            if not title:
                continue
            url = f"https://{self.lang}.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="()_,'-.:")
            results.append(
                SearchResult(
                    title=title, url=url, snippet=truncate(strip_tags(str(hit.get("snippet") or "")), 300),
                    date=parse_date(hit.get("timestamp")), source="Wikipedia", backend=self.name,
                    rank=len(results) + 1, extra={"date_is_last_edit": True},
                )
            )
        return results
