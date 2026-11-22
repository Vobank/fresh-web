"""Namespace-agnostic RSS / Atom / RDF parsing with a lenient fallback for broken feeds."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from .dates import parse_date
from .sanitize import clean, collapse_ws

_DOCTYPE_ENTITY = re.compile(r"<!ENTITY", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]{0,2000}>")
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|br|li|ul|ol|tr|td|th|table|h[1-6]|blockquote|pre|section|article|hr|font)\b[^>]{0,2000}>",
    re.IGNORECASE,
)


def truncate_title(title: str, limit: int = 300) -> str:
    return title if len(title) <= limit else title[:limit].rstrip() + "…"


@dataclass
class FeedItem:
    title: str
    link: str
    date: Optional[datetime]
    summary: str
    source: str = ""
    source_url: str = ""


def strip_tags(fragment: str) -> str:
    """Turn an HTML fragment (e.g. an RSS description) into plain text."""
    text = _BLOCK_TAG_RE.sub(" ", fragment or "")
    text = _TAG_RE.sub("", text)
    return collapse_ws(clean(html.unescape(text)))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _child(el: ET.Element, *names: str) -> Optional[ET.Element]:
    for child in el:
        if _local(child.tag) in names:
            return child
    return None


_FIELD_CAP = 20_000  # characters taken from one feed field (titles and summaries are cut far shorter later)


def _text(el: Optional[ET.Element], cap: int = _FIELD_CAP) -> str:
    """Text of *el*'s subtree, at most *cap* characters (a hostile feed can nest megabytes inside one field)."""
    if el is None:
        return ""
    parts: List[str] = []
    size = 0
    for piece in el.itertext():
        parts.append(piece)
        size += len(piece)
        if size >= cap:
            break
    return "".join(parts)[:cap].strip()


def _items(root: ET.Element):
    """Top-level item/entry elements, in document order; items nested inside an item are not separate items
    (re-reading every nested subtree made deeply nested feeds cost O(depth x size))."""
    stack = [root]
    while stack:
        el = stack.pop()
        if _local(el.tag) in ("item", "entry"):
            yield el
            continue
        stack.extend(reversed(list(el)))


def _link(item: ET.Element) -> str:
    fallback = ""
    for child in item:
        if _local(child.tag) != "link":
            continue
        href = child.get("href")
        if href:
            rel = (child.get("rel") or "alternate").lower()
            if rel == "alternate":
                return href.strip()
            fallback = fallback or href.strip()
        elif (child.text or "").strip():
            return child.text.strip()
    guid = _child(item, "guid", "id")
    if guid is not None and (guid.text or "").strip().startswith(("http://", "https://")):
        return guid.text.strip()
    return fallback


def _clean_link(link: str) -> str:
    """Links end up in the agent's context too: drop invisible/bidi characters and whitespace."""
    return "".join(clean(link).split())


def is_feed(text: str) -> bool:
    head = text[:2000].lower()
    return "<rss" in head or "<feed" in head or ("<rdf:rdf" in head and "rss" in head)


def parse_feed(text: str) -> List[FeedItem]:
    """Parse a feed. Never raises; returns an empty list if nothing usable is found."""
    if not text:
        return []
    if _DOCTYPE_ENTITY.search(text):
        # Entity declarations enable "billion laughs" style attacks: don't hand them to expat.
        return _lenient(text)
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError:
        return _lenient(text)
    items: List[FeedItem] = []
    for el in _items(root):
        title = truncate_title(strip_tags(_text(_child(el, "title"), 2_000)))
        link = _clean_link(_link(el))
        date_el = _child(el, "pubdate", "published", "updated", "date", "issued", "created", "modified")
        summary_el = _child(el, "description", "summary", "content", "encoded")
        source_el = _child(el, "source")
        items.append(
            FeedItem(
                title=title,
                link=link,
                date=parse_date(_text(date_el)),
                summary=strip_tags(_text(summary_el)),
                source=collapse_ws(clean(_text(source_el))) if source_el is not None else "",
                source_url=_clean_link(source_el.get("url") or "") if source_el is not None else "",
            )
        )
        if len(items) >= 200:
            break
    return items


_LENIENT_MAX = 2_000_000  # characters of a broken feed worth scanning
_ITEM_OPEN = re.compile(r"<(?:item|entry)\b[^<>]{0,2000}>", re.IGNORECASE)
_CDATA = re.compile(r"\s*<!\[CDATA\[(.*?)\]\]>\s*", re.DOTALL)


def _field(block: str, lower: str, name: str) -> str:
    """Text of the first ``<name>`` element in *block*. Linear: one bounded open tag, one ``find``.

    *lower* is ``block.lower()``, computed once per block by the caller.
    """
    m = re.search(rf"<{re.escape(name)}\b[^<>]{{0,2000}}>", block, re.IGNORECASE)
    if not m or m.group(0).endswith("/>"):
        return ""
    end = lower.find(f"</{name.lower()}", m.end())
    value = block[m.end(): end if end >= 0 else len(block)]
    cdata = _CDATA.fullmatch(value)
    return (cdata.group(1) if cdata else value).strip()


def _lenient(text: str) -> List[FeedItem]:
    """Fallback for malformed feeds (unescaped '&', truncated documents, ...).

    Runs in linear time on any input: items are split at their opening tags and each field
    is located with one bounded regex plus one ``str.find``, so a hostile feed cannot make
    the parser backtrack.
    """
    text = text[:_LENIENT_MAX]
    starts = [m for m in _ITEM_OPEN.finditer(text)]
    items: List[FeedItem] = []
    for i, m in enumerate(starts[:200]):
        stop = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        block = text[m.end():stop]
        lower = block.lower()
        for closing in ("</item", "</entry"):
            cut = lower.find(closing)
            if cut >= 0:
                block, lower = block[:cut], lower[:cut]
                break
        link = _field(block, lower, "link")
        if not link:
            href = re.search(r"<link\b[^<>]{0,2000}?href=[\"']([^\"'<>]{1,4000})", block, re.IGNORECASE)
            link = href.group(1) if href else ""
        date_raw = (
            _field(block, lower, "pubDate") or _field(block, lower, "published")
            or _field(block, lower, "updated") or _field(block, lower, "dc:date")
        )
        items.append(
            FeedItem(
                title=truncate_title(strip_tags(_field(block, lower, "title")[:2_000])),
                link=_clean_link(html.unescape(strip_tags(link))),
                date=parse_date(strip_tags(date_raw)),
                summary=strip_tags(_field(block, lower, "description") or _field(block, lower, "summary")),
                source=strip_tags(_field(block, lower, "source")),
            )
        )
    return [i for i in items if i.title or i.link]
