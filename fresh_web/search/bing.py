"""Bing web results from its plain HTML result page (www.bing.com/search): the second general web engine.

Chosen after trying the keyless candidates: Mojeek answers a script with a captcha, Brave Search wraps every link in
an opaque redirect, DuckDuckGo is the engine that blocks. Bing returns ordinary HTML and puts the real target of each
result in the ``u`` parameter of its click-tracking link (base64), so no result needs a second request.
"""

from __future__ import annotations

import base64
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

from ..dates import find_date_in_text
from ..htmldom import Node, parse_html
from ..sanitize import clean, collapse_ws, truncate
from ..urls import host_of, is_http_url
from .base import Backend, BackendError, BlockedError, SearchResult

_OPERATORS = re.compile(r"(?<!\S)-?site:\S+|\bOR\b")
# A result must contain at least a third of the query's content terms (and one at least): live, the pages
# about "Firefox release this week" name the product but rarely "week"; decoys share none of the terms.
MIN_TOPIC_SHARE = 1 / 3
_REL = re.compile(r"^(\d{1,4})\s*(minute|hour|day|week)s?\s+ago\b", re.IGNORECASE)  # bounded: a date never overflows
_UNIT = {"minute": timedelta(minutes=1), "hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(weeks=1)}


def bing_web_target(href: str) -> Optional[str]:
    """The real URL behind a ``bing.com/ck/a?...&u=a1<base64>`` link (a plain link is returned as it is)."""
    href = href.strip()
    try:
        parts = urlsplit(href)
    except ValueError:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if host == "bing.com" or host.endswith(".bing.com"):  # not dubbing.com or webbing.com
        token = parse_qs(parts.query).get("u", [""])[0]
        if not token.startswith("a1"):
            return None
        raw = token[2:]
        try:
            target = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
        return target if is_http_url(target) else None
    return href if is_http_url(href) else None


def _text(node: Optional[Node]) -> str:
    return collapse_ws(clean(node.text())) if node is not None else ""


def _split_date(snippet: str, now: datetime):
    """Bing starts a snippet with its date ('2 days ago · text', 'Jul 10, 2026 · text')."""
    head, sep, rest = snippet.partition(" · ")
    if not sep or len(head) > 30:
        return snippet, None
    m = _REL.match(head)
    if m:
        age = int(m.group(1)) * _UNIT[m.group(2).lower()]
        # Bing writes "N days ago" for recent pages only: an age of years is a snippet's own text, not Bing's date
        return (rest, now - age) if age <= timedelta(days=366) else (snippet, None)
    date = find_date_in_text(head)
    return (rest, date) if date else (snippet, None)


def parse_bing_results(html: str, now: Optional[datetime] = None) -> List[SearchResult]:
    now = now or datetime.now(timezone.utc)
    doc = parse_html(html)
    results: List[SearchResult] = []
    for item in doc.root.iter("li"):
        if "b_algo" not in item.classes:
            continue
        h2 = next(item.iter("h2"), None)
        link = next(h2.iter("a"), None) if h2 is not None else None
        if link is None:
            continue
        url = bing_web_target(link.get("href"))
        title = _text(link)
        if not url or not title:
            continue
        para = next((p for p in item.iter("p")), None)
        snippet, date = _split_date(_text(para), now)
        results.append(
            SearchResult(title=title, url=url, snippet=truncate(snippet, 300), date=date,
                         source=host_of(url), backend="bing-web", rank=len(results) + 1)
        )
    return results


def on_topic_results(query: str, results: List[SearchResult]) -> List[SearchResult]:
    """Drop results that share too few of the query's content terms (Bing pads thin queries with decoys such as
    'fastapi dependency injection' -> Fitbit). Uses the research module's tokenizer and term matcher."""
    from ..research import _has_term, tokenize  # lazy: research imports the search package

    terms = list(dict.fromkeys(tokenize(_OPERATORS.sub(" ", query), query=True)))
    if not terms:
        return results
    kept = []
    for r in results:
        vocab = set(tokenize(f"{r.title} {r.snippet}"))
        share = sum(1 for t in terms if _has_term(t, vocab)) / len(terms)
        if share >= MIN_TOPIC_SHARE - 1e-9 and share > 0:
            kept.append(r)
    for i, r in enumerate(kept, 1):
        r.rank = i
    return kept


class BingWeb(Backend):
    name = "bing-web"
    # The page has no working date filter (filters=ex1:"ez2" returned the same results as no filter), so a
    # freshness-limited search must not trust its undated results: the ranker discounts them.
    native_freshness = False
    site_operators = "or"
    fallback_tier = 0
    general = True

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        params = {"q": query}
        if self.region.lower() != "wt-wt":  # DuckDuckGo's no-region: no market at all
            lang, _, country = self.region.partition("-")
            market = f"{(lang or 'en').lower()}-{(country or 'US').upper()}"
            params.update({"setlang": market, "cc": market.split("-", 1)[1], "mkt": market})
        resp = self._get("https://www.bing.com/search?" + urlencode(params))
        html = resp.body.decode("utf-8", errors="replace")
        results = parse_bing_results(html)
        if not results:
            if "b_algo" in html:
                # result items that none parse: the markup changed under us — an error to see, not an empty answer
                raise BackendError("no parsable results (page layout may have changed)")
            if "b_results" in html:
                return []  # a results page with nothing in it
            # A captcha or consent page served with HTTP 200: treated as a block (the breaker rests the backend).
            raise BlockedError("no results page (captcha, block or page layout changed)")
        return on_topic_results(query, results)[:limit]  # all decoys: answered nothing, which is not a block
