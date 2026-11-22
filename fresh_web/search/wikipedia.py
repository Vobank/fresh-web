"""Wikipedia full-text search API (encyclopedic fallback)."""

from __future__ import annotations

import re
from typing import Dict, FrozenSet, List, Tuple
from urllib.parse import quote, urlencode

from ..dates import parse_date
from ..feeds import strip_tags
from ..sanitize import clean, collapse_ws, truncate
from .base import Backend, BackendError, SearchResult


# Non-Latin scripts and the Wikipedia that a query written in them should go to; the configured language
# is kept when it is written in the same script (FRESH_WEB_WIKI_LANG=be or bg for a Cyrillic query).
_SCRIPTS: Tuple[Tuple[str, "re.Pattern[str]", str, FrozenSet[str]], ...] = tuple(
    (name, re.compile(chars), lang, frozenset(same.split()))
    for name, chars, lang, same in (
        ("kana", "[぀-ヿㇰ-ㇿｦ-ﾟ]", "ja", "ja"),
        ("hangul", "[ᄀ-ᇿ㄰-㆏가-힯]", "ko", "ko"),
        ("han", "[㐀-䶿一-鿿豈-﫿]", "zh", "zh ja zh-yue zh-classical wuu gan"),
        ("cyrillic", "[Ѐ-ӿ]", "ru", "ru uk be be-tarask bg sr mk kk ky tg tt ba cv ce mn sah os"),
        ("arabic", "[؀-ۿݐ-ݿ]", "ar", "ar fa ur ps ckb arz azb sd ug"),
        ("hebrew", "[֐-׿]", "he", "he yi"),
        ("greek", "[Ͱ-Ͽἀ-῿]", "el", "el"),
        ("devanagari", "[ऀ-ॿ]", "hi", "hi mr ne sa"),
        ("thai", "[฀-๿]", "th", "th"),
    )
)
_UKRAINIAN = re.compile("[іїєґІЇЄҐ]")  # і ї є ґ
_PERSIAN = re.compile("[پچژگ]")  # پ چ ژ گ


def lang_for_query(query: str, configured: str) -> str:
    """The Wikipedia language for *query*: for a Latin-script query, the language it reads as when that
    is French, Spanish, Portuguese, German, Italian, Turkish or Polish ("¿Cuál es la capital de
    Australia?" searches es.wikipedia.org), else the configured one; for queries in another script, the
    configured language when it is written in that script, otherwise the script's main language, so
    "Население Токио" searches ru.wikipedia.org and "東京の人口" ja.wikipedia.org."""
    counts: Dict[str, int] = {name: len(pattern.findall(query)) for name, pattern, _, _ in _SCRIPTS}
    if counts["kana"]:  # Japanese mixes kana with Han characters
        counts["kana"] += counts.pop("han")
    name, n = max(counts.items(), key=lambda item: item[1])
    if n < 2:  # a stray symbol ("π", "€") does not make a query Greek or Arabic
        from ..research import question_language  # imported here: research imports the search package

        return question_language(query) or configured
    _, _, lang, same = next(entry for entry in _SCRIPTS if entry[0] == name)
    # Letters Russian and Arabic lack: і ї є ґ are Ukrainian, پ چ ژ گ Persian.
    if name == "cyrillic" and _UKRAINIAN.search(query) and configured not in ("uk", "be", "be-tarask"):
        return "uk"
    if name == "arabic" and _PERSIAN.search(query) and configured not in ("fa", "ur", "ps", "ckb", "azb", "sd", "ug"):
        return "fa"
    return configured if configured in same else lang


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
        lang = lang_for_query(query, self.lang)
        data = self._json(f"https://{lang}.wikipedia.org/w/api.php?" + urlencode(params))
        try:
            hits = data["query"]["search"]
        except (KeyError, TypeError):
            raise BackendError("unexpected response shape") from None
        results: List[SearchResult] = []
        for hit in hits:
            title = collapse_ws(clean(str(hit.get("title") or "")))
            if not title:
                continue
            url = f"https://{lang}.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="()_,'-.:")
            results.append(
                SearchResult(
                    title=title, url=url, snippet=truncate(strip_tags(str(hit.get("snippet") or "")), 300),
                    date=parse_date(hit.get("timestamp")), source="Wikipedia", backend=self.name,
                    rank=len(results) + 1, extra={"date_is_last_edit": True},
                )
            )
        return results
