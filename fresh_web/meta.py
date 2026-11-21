"""Page metadata: title, author, site, published/modified dates, language, canonical URL."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from .dates import parse_date
from .htmldom import Document, Node
from .sanitize import clean, collapse_ws, truncate

_ARTICLE_TYPES = {
    "article", "newsarticle", "blogposting", "techarticle", "report", "scholarlyarticle",
    "analysisnewsarticle", "reportagenewsarticle", "opinionnewsarticle", "liveblogposting",
    "webpage", "posting", "socialmediaposting", "discussionforumposting", "howto", "qapage",
}


@dataclass
class PageMeta:
    title: str = ""
    author: str = ""
    site: str = ""
    description: str = ""
    published: Optional[datetime] = None
    modified: Optional[datetime] = None
    lang: str = ""
    canonical: str = ""


def _metas(doc: Document) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for node in doc.root.iter("meta"):
        key = (node.get("property") or node.get("name") or node.get("itemprop") or node.get("http-equiv")).strip().lower()
        content = node.get("content").strip()
        if key and content and key not in out:
            out[key] = content
    return out


def _walk_json(obj: Any, depth: int = 0) -> Iterable[Dict[str, Any]]:
    if depth > 6:
        return
    if isinstance(obj, list):
        for item in obj[:50]:
            yield from _walk_json(item, depth + 1)
    elif isinstance(obj, dict):
        yield obj
        for key in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement"):
            if key in obj:
                yield from _walk_json(obj[key], depth + 1)


def _types(obj: Dict[str, Any]) -> List[str]:
    t = obj.get("@type", [])
    if isinstance(t, str):
        t = [t]
    return [str(x).lower() for x in t if isinstance(x, (str, int))]


def _name(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("name") or "")
    if isinstance(value, list):
        names = [_name(v) for v in value[:4]]
        return ", ".join(n for n in names if n)
    return ""


def _json_ld(doc: Document) -> Dict[str, Any]:
    best: Dict[str, Any] = {}
    for raw in doc.json_ld[:20]:
        try:
            data = json.loads(raw.strip().rstrip(";"))
        except (ValueError, RecursionError):
            continue
        for obj in _walk_json(data):
            types = _types(obj)
            if not any(t in _ARTICLE_TYPES for t in types):
                continue
            score = 2 if any(t not in ("webpage",) for t in types) else 1
            if score > best.get("_score", 0):
                best = dict(obj)
                best["_score"] = score
    return best


def _looks_like_name(text: str) -> bool:
    return 1 < len(text) <= 80 and not text.lower().startswith(("http://", "https://")) and "\n" not in text


def _first_time(doc: Document) -> Optional[str]:
    fallback = None
    for node in doc.root.iter("time"):
        value = node.get("datetime") or collapse_ws(node.text())
        if not value:
            continue
        hints = " ".join([node.get("itemprop"), node.get("class"), node.get("pubdate")]).lower()
        if node.get("itemprop").lower() == "datepublished" or "publish" in hints or "pubdate" in node.attrs:
            return value
        if fallback is None:
            fallback = value
    return fallback


def extract_meta(doc: Document, http_headers: Optional[Dict[str, str]] = None) -> PageMeta:
    """Metadata written in the page. The HTTP Last-Modified header is deliberately not used as the
    article date: servers update it whenever a page is regenerated, which makes old articles look new
    (the reader reports it separately as the server's Last-Modified)."""
    m = _metas(doc)
    ld = _json_ld(doc)
    meta = PageMeta()

    title_candidates = [m.get("og:title"), m.get("twitter:title"), _name(ld.get("headline")), doc.title]
    h1 = doc.find("h1")
    if h1 is not None:
        title_candidates.append(collapse_ws(h1.text()))
    for cand in title_candidates:
        cand = collapse_ws(clean(cand or ""))
        if cand:
            meta.title = truncate(cand, 300)
            break

    for cand in (
        _name(ld.get("author")),
        m.get("author"),
        m.get("article:author"),
        m.get("parsely-author"),
        m.get("sailthru.author"),
        m.get("dc.creator"),
        m.get("twitter:creator"),
    ):
        cand = collapse_ws(clean(cand or ""))
        if cand and _looks_like_name(cand):
            meta.author = cand
            break
    if not meta.author:
        for node in doc.root.iter():
            if node.get("rel").lower() == "author" or node.get("itemprop").lower() == "author":
                cand = collapse_ws(clean(node.text()))
                if _looks_like_name(cand):
                    meta.author = cand
                    break

    meta.site = collapse_ws(clean(m.get("og:site_name") or m.get("application-name") or _name(ld.get("publisher")) or ""))[:100]
    meta.description = truncate(collapse_ws(clean(m.get("og:description") or m.get("description") or "")), 400)

    for raw in (
        ld.get("datePublished"),
        m.get("article:published_time"),
        m.get("og:published_time"),
        m.get("datepublished"),
        m.get("publish-date"),
        m.get("pubdate"),
        m.get("publishdate"),
        m.get("parsely-pub-date"),
        m.get("sailthru.date"),
        m.get("dc.date"),
        m.get("dc.date.issued"),
        m.get("dcterms.created"),
        m.get("citation_publication_date"),
        m.get("date"),
        ld.get("dateCreated"),
        _first_time(doc),
    ):
        if isinstance(raw, str) and raw.strip():
            dt = parse_date(raw)
            if dt:
                meta.published = dt
                break

    for raw in (
        ld.get("dateModified"),
        m.get("article:modified_time"),
        m.get("og:updated_time"),
        m.get("datemodified"),
        m.get("last-modified"),
        m.get("dcterms.modified"),
    ):
        if isinstance(raw, str) and raw.strip():
            dt = parse_date(raw)
            if dt:
                meta.modified = dt
                break
    if meta.published and meta.modified and meta.modified < meta.published:
        meta.modified = None

    html = doc.find("html")
    if html is not None:
        meta.lang = html.get("lang").strip()[:20]
    for node in doc.root.iter("link"):
        if "canonical" in node.get("rel").lower().split() and node.get("href"):
            meta.canonical = node.get("href").strip()
            break
    return meta
