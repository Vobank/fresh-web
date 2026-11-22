"""Hacker News via the public Algolia API (great for tech/dev freshness)."""

from __future__ import annotations

import time
from typing import List
from urllib.parse import urlencode

from ..dates import FRESHNESS_DAYS, parse_date
from ..feeds import strip_tags
from ..sanitize import truncate
from ..urls import host_of
from .base import Backend, BackendError, SearchResult


class HackerNews(Backend):
    name = "hackernews"
    native_freshness = True
    weight = 0.9

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        from ..research import optional_words  # imported here: research imports the search package

        params = {"query": query, "tags": "story", "hitsPerPage": str(min(max(limit, 5), 30))}
        # Algolia returns only stories that contain every query word, so "what is the latest Rust
        # release" found nothing: stopwords and question words are optional (stories with them rank higher).
        optional = optional_words(query)
        if optional:
            params["optionalWords"] = ",".join(optional)
        endpoint = "search"
        if freshness in FRESHNESS_DAYS:
            since = int(time.time()) - FRESHNESS_DAYS[freshness] * 86400
            params["numericFilters"] = f"created_at_i>{since}"
            # Relevance search within the window, so a week of results isn't just "newest".
        data = self._json(f"https://hn.algolia.com/api/v1/{endpoint}?" + urlencode(params))
        hits = data.get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            raise BackendError("unexpected response shape")
        results: List[SearchResult] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            title = strip_tags(str(hit.get("title") or hit.get("story_title") or ""))
            object_id = str(hit.get("objectID") or "")
            if not (object_id.isascii() and object_id.isdigit()):
                object_id = ""  # HN item ids are numbers; anything else is not a real discussion link
            discussion = f"https://news.ycombinator.com/item?id={object_id}" if object_id else ""
            url = str(hit.get("url") or "") or discussion
            if not title or not url:
                continue
            points = int(hit.get("points") or 0)
            comments = int(hit.get("num_comments") or 0)
            text = strip_tags(str(hit.get("story_text") or ""))
            snippet = f"{points} points, {comments} comments on Hacker News"
            if text:
                snippet += " — " + truncate(text, 200)
            results.append(
                SearchResult(
                    title=title, url=url, snippet=snippet,
                    date=parse_date(hit.get("created_at")) or parse_date(hit.get("created_at_i")),
                    source=host_of(url) if url != discussion else "news.ycombinator.com",
                    backend=self.name, rank=len(results) + 1,
                    extra={"points": points, "comments": comments, "discussion": discussion},
                )
            )
        # Algolia relevance ignores popularity; nudge well-discussed stories up a little.
        results.sort(key=lambda r: (-(r.extra.get("points", 0) >= 50), r.rank))
        for i, r in enumerate(results, 1):
            r.rank = i
        return results[:limit]
