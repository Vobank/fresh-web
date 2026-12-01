"""Keyless news search with real publish dates: Bing News RSS and Google News RSS."""

from __future__ import annotations

import re
from typing import List
from urllib.parse import parse_qs, quote_plus, urlencode, urlsplit

from ..feeds import parse_feed
from ..sanitize import truncate
from ..urls import host_of, is_http_url
from .base import Backend, BackendError, SearchResult

_BING_INTERVAL = {"day": '"7"', "week": '"8"', "month": '"9"'}
_GOOGLE_WHEN = {"day": "1d", "week": "7d", "month": "30d", "year": "1y"}


def bing_target(link: str) -> str:
    """Bing wraps article links in apiclick.aspx?...&url=<real url>."""
    try:
        parts = urlsplit(link)
    except ValueError:
        return link
    if (parts.hostname or "").endswith("bing.com"):
        target = parse_qs(parts.query).get("url", [""])[0]
        if is_http_url(target):
            return target
    return link


def _region_parts(region: str):
    if region.lower() == "wt-wt":  # DuckDuckGo's no-region: the news engines have no such edition
        return "en", "US"
    lang, _, country = region.partition("-")
    return (lang or "en").lower(), (country or "US").upper()


# Spanish-speaking countries Google News serves with its Latin American edition (es-419); Spain is "ES:es".
_ES_419 = frozenset("AR BO CL CO CR CU DO EC GT HN MX NI PA PE PR PY SV US UY VE 419".split())


def google_edition(lang: str, country: str):
    """(hl, gl, ceid) of the Google News edition for a locale, as Google names them: Chinese by script
    (CN:zh-Hans, TW:zh-Hant), Brazil as pt-419, Portugal as pt-150, Latin America as es-419. A plain
    "BR:pt" or "CN:zh" answers with a redirect."""
    if lang == "zh":
        edition = {"TW": "zh-Hant", "HK": "zh-Hant"}.get(country, "zh-Hans")
        return f"zh-{country}", country, f"{country}:{edition}"
    if lang == "pt":
        if country == "PT":
            return "pt-PT", "PT", "PT:pt-150"
        country = "BR" if country in ("BR", "419") else country
        return "pt-BR", country, f"{country}:pt-419"
    if lang == "es" and country in _ES_419:
        country = "MX" if country == "419" else country
        return "es-419", country, f"{country}:es-419"
    return f"{lang}-{country}", country, f"{country}:{lang}"


class BingNews(Backend):
    name = "bing-news"
    native_freshness = True
    site_operators = "or"

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        lang, country = _region_parts(self.region)
        params = {"q": query, "format": "rss", "mkt": f"{lang}-{country}", "setlang": f"{lang}-{country}"}
        if freshness in _BING_INTERVAL:
            params["qft"] = f"interval={_BING_INTERVAL[freshness]}"
        resp = self._get("https://www.bing.com/news/search?" + urlencode(params))
        text = resp.body.decode("utf-8", errors="replace")
        if "<rss" not in text[:500].lower():
            raise BackendError("did not return RSS (blocked or format changed)")
        results: List[SearchResult] = []
        for item in parse_feed(text):
            url = bing_target(item.link)
            if not url or not item.title:
                continue
            results.append(
                SearchResult(
                    title=item.title, url=url, snippet=truncate(item.summary, 300), date=item.date,
                    source=item.source or host_of(url), backend=self.name, rank=len(results) + 1,
                )
            )
            if len(results) >= limit:
                break
        return results


class GoogleNews(Backend):
    name = "google-news"
    native_freshness = True
    site_operators = "or"
    weight = 0.9

    def search(self, query: str, freshness: str, limit: int) -> List[SearchResult]:
        lang, country = _region_parts(self.region)
        q = query + (f" when:{_GOOGLE_WHEN[freshness]}" if freshness in _GOOGLE_WHEN else "")
        hl, gl, ceid = google_edition(lang, country)
        url = "https://news.google.com/rss/search?q=" + quote_plus(q) + f"&hl={hl}&gl={gl}&ceid={ceid}"
        resp = self._get(url)
        text = resp.body.decode("utf-8", errors="replace")
        if "<rss" not in text[:500].lower():
            raise BackendError("did not return RSS (blocked or format changed)")
        results: List[SearchResult] = []
        for item in parse_feed(text):
            if not item.title or not item.link:
                continue
            title = item.title
            source = item.source
            if source and title.endswith(" - " + source):
                title = title[: -len(source) - 3].rstrip()
            elif not source:
                m = re.match(r"^(.*) - ([^-]{2,60})$", title)
                if m:
                    title, source = m.group(1), m.group(2)
            results.append(
                SearchResult(
                    title=title, url=item.link, snippet="", date=item.date,
                    source=source or host_of(item.source_url), backend=self.name, rank=len(results) + 1,
                    extra={"publisher_url": item.source_url, "redirect": True},
                )
            )
            if len(results) >= limit:
                break
        return results
