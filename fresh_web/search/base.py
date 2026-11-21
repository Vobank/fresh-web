"""Shared types for search backends."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..fetcher import FetchError, Fetcher, Response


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


class BackendError(Exception):
    """A backend failed in a way worth reporting (blocked, bad response, ...)."""


class Backend:
    """Base class. Subclasses set ``name`` and implement :meth:`search`.

    ``native_freshness`` is True when the backend filters by date server-side, so
    undated results from it can still be trusted to respect the freshness window.
    """

    name = "base"
    native_freshness = False
    weight = 1.0

    def __init__(self, fetcher: Fetcher, region: str = "en-US") -> None:
        self.fetcher = fetcher
        self.region = region

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:  # pragma: no cover
        raise NotImplementedError

    # helpers -----------------------------------------------------------------
    def _get(self, url: str, **kwargs: Any) -> Response:
        resp = self.fetcher.request(url, timeout=kwargs.pop("timeout", 12.0), **kwargs)
        if resp.status == 429:
            raise BackendError("rate limited (HTTP 429)")
        if resp.status in (401, 403):
            raise BackendError(f"access denied (HTTP {resp.status})")
        if not resp.ok():
            raise BackendError(f"HTTP {resp.status}")
        return resp

    def _json(self, url: str, **kwargs: Any) -> Any:
        resp = self._get(url, **kwargs)
        try:
            return json.loads(resp.body.decode("utf-8", errors="replace"))
        except (ValueError, RecursionError):
            raise BackendError("response is not JSON (the API may have changed)") from None


__all__ = ["Backend", "BackendError", "FetchError", "SearchResult"]
