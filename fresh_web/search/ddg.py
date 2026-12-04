"""DuckDuckGo via its no-JavaScript HTML endpoints (html.duckduckgo.com, lite fallback)."""

from __future__ import annotations

import logging
import time
from typing import List, Optional, Sequence
from urllib.parse import parse_qs, urlencode, urlsplit

from ..dates import find_date_in_text
from ..fetcher import FetchError
from ..htmldom import Node, parse_html
from ..sanitize import clean, collapse_ws, truncate
from ..urls import host_of, is_http_url
from .base import Backend, BackendError, BlockedError, PartialResults, SearchResult, merge_by_rank

log = logging.getLogger("fresh_web.search.ddg")

_DF = {"day": "d", "week": "w", "month": "m", "year": "y"}


# DuckDuckGo region codes that are not simply "<country>-<language>" ("ja-JP" is "jp-jp", not "jp-ja").
_KL_LANG = {"ja": "jp-jp", "ko": "kr-kr", "ar": "xa-ar"}
_KL_LOCALE = {"en-gb": "uk-en", "zh-tw": "tw-tzh", "zh-hk": "hk-tzh", "nb-no": "no-no", "nn-no": "no-no",
              "no-no": "no-no", "sl-si": "sl-sl", "es-us": "ue-es", "ca-es": "ct-ca", "es-419": "xl-es"}
# Locales DuckDuckGo has no region for (it has no Singapore Chinese): no region rather than an invalid code.
_KL_NONE = {"zh-sg"}


def ddg_region(region: str) -> str:
    lang, _, country = region.partition("-")
    if not country:
        return "wt-wt"
    lang, country = lang.lower(), country.lower()
    if f"{lang}-{country}" in _KL_NONE:
        return "wt-wt"
    return _KL_LOCALE.get(f"{lang}-{country}") or _KL_LANG.get(lang) or f"{country}-{lang}"


def unwrap(href: str) -> Optional[str]:
    """Resolve DDG redirect links (``//duckduckgo.com/l/?uddg=...``) and drop ad links."""
    if not href:
        return None
    if href.startswith("//"):
        href = "https:" + href
    parts = urlsplit(href)
    host = (parts.hostname or "").lower()
    if host.endswith("duckduckgo.com"):
        if parts.path.startswith("/y.js"):
            return None  # sponsored result
        target = parse_qs(parts.query).get("uddg", [""])[0]
        return target if is_http_url(target) else None
    return href if is_http_url(href) else None


def _is_blocked(html: str) -> bool:
    low = html.lower()
    return "anomaly-modal" in low or "bots use duckduckgo too" in low or "challenge-form" in low


def _text(node: Optional[Node]) -> str:
    return collapse_ws(clean(node.text())) if node is not None else ""


def parse_html_results(html: str) -> List[SearchResult]:
    doc = parse_html(html)
    results: List[SearchResult] = []
    for node in doc.root.iter("div"):
        classes = node.classes
        if "result" not in classes or "result--ad" in classes or "result--no-result" in classes:
            continue
        title_a = next((a for a in node.iter("a") if "result__a" in a.classes), None)
        if title_a is None:
            continue
        url = unwrap(title_a.get("href"))
        if not url:
            continue
        snippet_node = next((n for n in node.iter() if "result__snippet" in n.classes), None)
        snippet = _text(snippet_node)
        results.append(
            SearchResult(
                title=_text(title_a),
                url=url,
                snippet=truncate(snippet, 300),
                date=find_date_in_text(snippet),
                source=host_of(url),
                backend="duckduckgo",
                rank=len(results) + 1,
            )
        )
    return results


def parse_lite_results(html: str) -> List[SearchResult]:
    doc = parse_html(html)
    results: List[SearchResult] = []
    links = [a for a in doc.root.iter("a") if "result-link" in a.classes]
    snippets = [td for td in doc.root.iter("td") if "result-snippet" in td.classes]
    for i, a in enumerate(links):
        url = unwrap(a.get("href"))
        if not url:
            continue
        snippet = _text(snippets[i]) if i < len(snippets) else ""
        results.append(
            SearchResult(
                title=_text(a), url=url, snippet=truncate(snippet, 300), date=find_date_in_text(snippet),
                source=host_of(url), backend="duckduckgo", rank=len(results) + 1,
            )
        )
    return results


_ENDPOINTS = {"html": ("https://html.duckduckgo.com/html/", parse_html_results),
              "lite": ("https://lite.duckduckgo.com/lite/", parse_lite_results)}


class DuckDuckGo(Backend):
    name = "duckduckgo"
    native_freshness = True
    general = True
    site_operators = "single"  # site: and -site: are documented; OR between sites is not

    # The extra region's request starts only while this much of the time budget is left, and gets the rest as its
    # timeout: both requests fit inside the engine's 15-second deadline per backend.
    region_budget = 12.5
    min_extra_time = 3.0

    def __init__(self, fetcher, region: str = "en-US", also_region: str = "") -> None:
        super().__init__(fetcher, region)
        # A second region asked for the same query (the default one, next to the query's own language): its
        # results are merged in after the first region's, rank by rank.
        self.also_region = also_region if also_region and also_region != region else ""
        self.skip_extra = ""  # why the second region is not asked this time (the answer is then cached briefly)
        self.answered_by = ""  # the endpoint ("html" or "lite") that gave the last answer

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        started = time.monotonic()
        first = self._search_region(query, self.region, freshness, limit)  # its failure is the backend's failure
        if not self.also_region:
            return first
        left = self.region_budget - (time.monotonic() - started)
        what = f"the {self.also_region} query"
        skip = self.skip_extra or ("out of time" if self.cancel.is_set() or left < self.min_extra_time else "")
        if skip:
            return PartialResults(first, f"{what} was not asked ({skip}); results are incomplete", cache_short=True)
        try:
            # One request, within the time left, to the endpoint that just answered: html normally; lite when the
            # html endpoint refused the leading query, so that the extra query does not meet that block again.
            second = self._search_region(query, self.also_region, freshness, limit, timeout=min(12.0, left),
                                         endpoints=(self.answered_by,))
        except Exception as exc:  # a parsing bug, too: the leading region's answer stands
            known = isinstance(exc, (BackendError, FetchError))
            reason = str(exc) if known else f"internal error: {type(exc).__name__}"
            return PartialResults(first, f"{what} failed: {reason}; results are incomplete",
                                  blocked=reason if isinstance(exc, BlockedError) else "", cache_short=True)
        return merge_by_rank([first, second], limit)

    def search_scoped(self, query: str, freshness: str, limit: int, scope) -> List[SearchResult]:
        self.also_region = ""  # site queries (up to 3) are asked in one region only, or the requests would multiply
        return super().search_scoped(query, freshness, limit, scope)

    def _search_region(self, query: str, region: str, freshness: str, limit: int, timeout: float = 12.0,
                       endpoints: Sequence[str] = ("html", "lite")) -> List[SearchResult]:
        form = {"q": query, "kl": ddg_region(region)}
        if freshness in _DF:
            form["df"] = _DF[freshness]
        body = urlencode(form).encode("ascii")
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Referer": "https://html.duckduckgo.com/"}
        errors: List[str] = []
        blocked = 0
        for which in endpoints:
            endpoint, parser = _ENDPOINTS[which]
            if errors and self.cancel.is_set():
                break  # the answer is no longer awaited (deadline passed): no further endpoint is tried
            try:
                resp = self.fetcher.request(endpoint, method="POST", data=body, headers=headers, timeout=timeout)
            except FetchError as exc:
                errors.append(str(exc))
                continue
            html = resp.body.decode("utf-8", errors="replace")
            if resp.status == 202 or _is_blocked(html):
                errors.append("bot challenge")
                blocked += 1
                continue
            if resp.status in (403, 429):
                errors.append(f"HTTP {resp.status}")
                blocked += 1
                continue
            if not resp.ok():
                errors.append(f"HTTP {resp.status}")
                continue
            results = parser(html)
            if results or "no-results" in html or "No results." in html:
                self.answered_by = which
                return results[:limit]
            errors.append("no parsable results (page layout may have changed)")
        reason = "; ".join(dict.fromkeys(errors)) or "failed"  # both endpoints often fail alike
        # Every endpoint refused us: a block, not a hiccup (the engine cools the backend down).
        raise (BlockedError if blocked and blocked == len(errors) else BackendError)(reason)
