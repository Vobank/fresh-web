"""DuckDuckGo via its no-JavaScript HTML endpoints (html.duckduckgo.com, lite fallback)."""

from __future__ import annotations

import logging
from typing import List, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from ..dates import find_date_in_text
from ..fetcher import FetchError
from ..htmldom import Node, parse_html
from ..sanitize import clean, collapse_ws, truncate
from ..urls import host_of, is_http_url
from .base import Backend, BackendError, SearchResult

log = logging.getLogger("fresh_web.search.ddg")

_DF = {"day": "d", "week": "w", "month": "m", "year": "y"}


def ddg_region(region: str) -> str:
    lang, _, country = region.partition("-")
    if not country:
        return "wt-wt"
    return f"{country.lower()}-{lang.lower()}"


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


class DuckDuckGo(Backend):
    name = "duckduckgo"
    native_freshness = True
    site_operators = "single"  # site: and -site: are documented; OR between sites is not

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        form = {"q": query, "kl": ddg_region(self.region)}
        if freshness in _DF:
            form["df"] = _DF[freshness]
        body = urlencode(form).encode("ascii")
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Referer": "https://html.duckduckgo.com/"}
        errors: List[str] = []
        for endpoint, parser in (
            ("https://html.duckduckgo.com/html/", parse_html_results),
            ("https://lite.duckduckgo.com/lite/", parse_lite_results),
        ):
            if errors and self.cancel.is_set():
                break  # the answer is no longer awaited (deadline passed): no further endpoint is tried
            try:
                resp = self.fetcher.request(endpoint, method="POST", data=body, headers=headers, timeout=12.0)
            except FetchError as exc:
                errors.append(str(exc))
                continue
            html = resp.body.decode("utf-8", errors="replace")
            if resp.status == 202 or _is_blocked(html):
                errors.append("bot challenge")
                continue
            if not resp.ok():
                errors.append(f"HTTP {resp.status}")
                continue
            results = parser(html)
            if results or "no-results" in html or "No results." in html:
                return results[:limit]
            errors.append("no parsable results (page layout may have changed)")
        raise BackendError("; ".join(dict.fromkeys(errors)) or "failed")  # both endpoints often fail alike
