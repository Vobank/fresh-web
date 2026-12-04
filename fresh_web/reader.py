"""Fetch a URL and turn it into clean text (HTML, feeds, JSON, plain text, PDF)."""

from __future__ import annotations

import codecs
import html
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

from . import __version__
from .cache import DiskCache
from .config import Config
from .dates import iso, parse_date
from .extract import Extraction, extract_html
from .feeds import is_feed, parse_feed, strip_tags
from .fetcher import FetchError, Fetcher, Response
from .pdf import extract_pdf
from .render import RenderError, Renderer, looks_js_rendered, shell_fingerprint, shell_targets
from .sanitize import clean, collapse_ws, hidden_removed, reset_hidden, truncate
from .urls import canonical, host_of

_META_CHARSET = re.compile(rb"""<meta[^>]{0,200}?charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]{2,40})""", re.IGNORECASE)
_XML_ENCODING = re.compile(rb"""^\s*<\?xml[^>]{0,200}?encoding\s*=\s*["']([A-Za-z0-9_.:-]{2,40})""", re.IGNORECASE)
_LATIN1_ALIASES = {"iso-8859-1", "iso8859-1", "latin1", "latin-1", "l1", "us-ascii", "ascii", "iso_8859-1"}
_HTML_TYPES = {"text/html", "application/xhtml+xml"}
_TEXT_TYPES = {"text/plain", "text/markdown", "text/x-markdown", "text/csv", "text/x-rst", "text/css", "text/javascript", "application/javascript"}
_JSON_TYPES = {"application/json", "application/ld+json", "application/problem+json", "text/json"}
_XML_TYPES = {"application/xml", "text/xml", "application/rss+xml", "application/atom+xml", "application/rdf+xml"}

_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,63}")

GOOGLE_NEWS_ARTICLE = re.compile(r"^https?://news\.google\.com/(rss/)?articles/", re.IGNORECASE)


def _codec(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    name = name.strip().strip("\"'").lower()
    if name in _LATIN1_ALIASES:
        return "cp1252"  # WHATWG: these labels mean windows-1252
    try:
        return codecs.lookup(name).name
    except LookupError:
        return None


def _wide(codec_name: str) -> bool:
    return codec_name.startswith(("utf-16", "utf-32"))


def decode_body(body: bytes, header_charset: Optional[str]) -> str:
    """Decode bytes using BOM > HTTP charset > <meta>/<?xml?> > UTF-8 > windows-1252."""
    for bom, enc in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be")):
        if body.startswith(bom):
            return body[len(bom):].decode(enc, errors="replace")
    candidates: List[str] = []
    head = body[:4096]
    enc = _codec(header_charset)
    if enc and not (_wide(enc) and b"\x00" not in head):
        # A UTF-16/32 label on bytes without a single NUL is wrong (markup would be full of them).
        candidates.append(enc)
    for rx in (_META_CHARSET, _XML_ENCODING):
        m = rx.search(head)
        if m:
            enc = _codec(m.group(1).decode("ascii", "ignore"))
            if enc and _wide(enc):
                # WHATWG: a UTF-16 label found by an ASCII prescan means UTF-8 (a real UTF-16
                # document starts with a BOM, handled above, and its label isn't readable as ASCII).
                enc = "utf-8"
            if enc and enc not in candidates:
                candidates.append(enc)
    for enc in candidates:
        try:
            return body.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if candidates:
        return body.decode(candidates[0], errors="replace")
    return body.decode("cp1252", errors="replace")


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    content_type: str
    kind: str  # html | feed | json | text | xml | pdf | binary
    text: str
    title: str = ""
    author: str = ""
    site: str = ""
    description: str = ""
    published: str = ""  # full ISO 8601 or ""
    modified: str = ""
    server_modified: str = ""  # HTTP Last-Modified: when the server last changed the file, not the article date
    lang: str = ""
    notes: List[str] = field(default_factory=list)
    hidden_removed: int = 0
    truncated: bool = False
    nav_blocks: List[str] = field(default_factory=list)  # parts of text that were blocks of links in the HTML

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Page":
        known = {f: data[f] for f in cls.__dataclass_fields__ if f in data}  # type: ignore[attr-defined]
        return cls(**known)

    @property
    def published_dt(self) -> Optional[datetime]:
        return _dt(self.published)

    @property
    def modified_dt(self) -> Optional[datetime]:
        return _dt(self.modified)

    @property
    def server_modified_dt(self) -> Optional[datetime]:
        return _dt(self.server_modified)


def _dt(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _safe_ctype(ctype: str) -> str:
    """The Content-Type is printed in notes: keep it to a plain media type token."""
    return ctype if _MEDIA_TYPE.fullmatch(ctype or "") else "unknown"


def _sniff(resp: Response, text_head: str) -> str:
    ctype = resp.content_type
    body = resp.body.lstrip()[:16]
    if body.startswith(b"%PDF") or ctype == "application/pdf":
        return "pdf"
    lower = text_head.lstrip()[:1000].lower()
    if ctype in _HTML_TYPES:
        return "feed" if is_feed(text_head) and "<html" not in lower else "html"
    if ctype in _JSON_TYPES or ctype.endswith("+json"):
        return "json"
    if ctype in _XML_TYPES or ctype.endswith("+xml"):
        return "feed" if is_feed(text_head) else "xml"
    if ctype in _TEXT_TYPES or ctype.startswith("text/"):
        if lower.startswith(("<!doctype html", "<html")):
            return "html"
        return "text"
    if not ctype or ctype in ("application/octet-stream", "binary/octet-stream"):
        if lower.startswith(("<!doctype html", "<html", "<head")):
            return "html"
        if lower.startswith("<?xml") or lower.startswith("<rss") or lower.startswith("<feed"):
            return "feed" if is_feed(text_head) else "xml"
        if lower.startswith(("{", "[")):
            return "json"
        if resp.body and b"\x00" not in resp.body[:2048]:
            return "text"
    return "binary"


def _challenge(text: str) -> bool:
    low = text[:20000].lower()
    return (
        "just a moment..." in low
        or "cf-chl" in low
        or "challenge-platform" in low
        or "attention required! | cloudflare" in low
        or "please enable cookies" in low and "cloudflare" in low
        or "captcha-delivery.com" in low
        or "px-captcha" in low
    )


def _needs_js(html: str, extracted: str) -> bool:
    if len(extracted) >= 400:
        return False
    low = html.lower()
    scripts = low.count("<script")
    return scripts >= 3 or "enable javascript" in low or "requires javascript" in low or 'id="root"></div>' in low or 'id="__next"' in low


def _fill_html(page: Page, ex: Extraction) -> None:
    page.text = ex.markdown
    page.title = ex.meta.title
    page.author = ex.meta.author
    page.site = ex.meta.site
    page.description = ex.meta.description
    page.published = ex.meta.published.isoformat() if ex.meta.published else ""
    page.modified = ex.meta.modified.isoformat() if ex.meta.modified else ""
    page.lang = ex.meta.lang
    page.hidden_removed = ex.hidden_removed
    page.nav_blocks = ex.nav_blocks


def _feed_title(raw: str) -> str:
    """The channel's <title> content as text: XML entities decoded (CDATA is literal), then as HTML,
    the way item titles are read."""
    parts = re.split(r"<!\[CDATA\[(.*?)\]\]>", raw, flags=re.DOTALL)
    text = "".join(part if i % 2 else html.unescape(part) for i, part in enumerate(parts))
    return strip_tags(text)[:300]


def _format_feed(text: str) -> str:
    items = parse_feed(text)
    if not items:
        return ""
    lines: List[str] = []
    for i, item in enumerate(items, 1):
        head = f"{i}. {item.title or '(untitled)'}"
        if item.date:
            head += f" · {iso(item.date)}"
        lines.append(head)
        if item.link:
            lines.append(f"   {item.link}")
        if item.summary:
            lines.append(f"   {truncate(item.summary, 300)}")
    return "\n".join(lines)


_JS_NOTE = ("page appears to be rendered by JavaScript; extracted text may be incomplete "
            "(fresh-web does not run JS — use a browser tool such as Playwright MCP for this site)")
_JS_NOTE_SCOPED = ("page appears to be rendered by JavaScript; extracted text may be incomplete (not rendered: with "
                   "include_domains / exclude_domains a browser could navigate out of the scope; read the page with "
                   "web_read, or use a browser tool such as Playwright MCP)")
_JS_NOTE_AUTO = ("page may be rendered by JavaScript; extracted text may be incomplete (fresh-web renders only pages "
                 "that look like empty JavaScript app shells — use a browser tool such as Playwright MCP for this site)")


class Reader:
    def __init__(self, config: Config, fetcher: Fetcher, cache: DiskCache, renderer: Optional[Renderer] = None) -> None:
        self.config = config
        self.fetcher = fetcher
        self.cache = cache
        # Optional JavaScript fallback (FRESH_WEB_RENDER=auto): asked only about pages that look like app shells.
        self.renderer = renderer

    def read(self, url: str, links: str = "dedupe", use_cache: bool = True, timeout: Optional[float] = None,
             url_check: Optional[Callable[[str], Optional[str]]] = None) -> Page:
        """Fetch and extract *url*. *url_check* is asked about every hop before it is contacted (see
        Fetcher.request); a page served from the cache is not re-checked, so callers check its final_url."""
        url = url.strip()
        if GOOGLE_NEWS_ARTICLE.match(url):
            raise FetchError(
                "unsupported",
                "news.google.com article links are JavaScript redirects and cannot be read directly; "
                "use the publisher URL (search with kind='news' returns Bing News results with direct links)",
            )
        # p5: pages read with the JavaScript fallback on, off and under a domain scope are different entries (an app
        # shell cached without rendering must not hide the rendered text, and the notes differ).
        # A read under a domain scope (url_check) never renders: a browser could leave the scope.
        mode = "scoped" if url_check is not None else "js" if self.renderer is not None else "nojs"
        key = f"v{__version__}|p5|{mode}|{canonical(url)}|{links}|{url}"
        if use_cache:
            hit = self.cache.get("page", key, self.config.read_ttl)
            if isinstance(hit, dict):
                try:
                    page = Page.from_dict(hit)
                    page.notes = list(page.notes) + ["served from cache"]
                    return page
                except TypeError:
                    pass
        page = self._fetch_and_parse(url, links, timeout, url_check)
        # A page whose rendering failed for a transient reason (timeout, busy slots, a flaky or slow page host, a render
        # that did not finish loading) is not cached: the next read should try again. So is an outcome caused by this
        # machine (no browser found, a policy: installing Chrome or removing the policy must take effect). Outcomes
        # caused by the page (a private address, a navigation the checks reject) are cached with their note: retrying
        # would only restart Chrome for the same answer.
        if use_cache and page.status < 400 and page.kind != "binary" and not getattr(page, "_volatile", False):
            self.cache.set("page", key, page.to_dict())
        return page

    def _render(self, url: str, ex: Extraction, links: str, headers: Dict[str, str], remaining: float,
                notes: List[str], shell: str = "") -> Tuple[Extraction, str, bool]:
        """Re-render *url* (already fetched, so its scope and robots.txt were checked) in a headless browser, within
        *remaining* seconds (what is left of the call's timeout after the fetch). Returns the extraction to use, the
        JavaScript note to add (empty when rendering helped) and whether the result must not be cached (a transient
        failure, a render that did not finish loading, or an outcome that depends on this machine)."""
        renderer = self.renderer
        assert renderer is not None
        if not renderer.available():
            why = getattr(renderer, "problem", lambda: "")()
            if why and not why.startswith("no Chrome"):
                return ex, (f"page appears to be rendered by JavaScript; extracted text may be incomplete (not "
                            f"rendered: {why})"), True
            return ex, ("page appears to be rendered by JavaScript; extracted text may be incomplete (no local Chrome "
                        "or Edge was found to render it: install one or set FRESH_WEB_BROWSER, or use a browser tool "
                        "such as Playwright MCP)"), True
        try:
            result = renderer.render(url, remaining, shell_fingerprint(shell),
                                     known_targets=shell_targets(shell, url))
        except RenderError as exc:
            return ex, (f"page appears to be rendered by JavaScript; rendering it with a local headless browser "
                        f"failed ({exc}); extracted text may be incomplete"), bool(getattr(exc, "transient", True))
        rendered = extract_html(result.html, url, links=links, headers=headers)
        if len(rendered.markdown.strip()) <= len(ex.markdown.strip()):
            return ex, (f"page appears to be rendered by JavaScript; a local headless {result.browser} rendered it "
                        "but produced no more text (login wall, blocked content or an empty app?)"
                        + (f"; {result.incomplete}, so this may be temporary" if result.incomplete else "")
                        ), bool(result.incomplete)
        meta, old = rendered.meta, ex.meta
        for attr in ("title", "author", "site", "description", "published", "modified", "lang"):
            if not getattr(meta, attr) and getattr(old, attr):
                setattr(meta, attr, getattr(old, attr))
        blocked = result.refused if result.blocked is None else result.blocked
        refused = (f"; {blocked} request(s) to non-public addresses were refused" if blocked else "")
        notes.append(f"the page needs JavaScript: text taken from the DOM rendered by a local headless "
                     f"{result.browser} (its network traffic went through fresh-web's address guard{refused})")
        if result.truncated:
            notes.append(f"rendered DOM truncated at {self.config.max_bytes:,} bytes (size cap)")
        if result.incomplete:
            # It added text, but the page had not finished loading: more may be missing, and the next read may do better.
            notes.append(f"rendered page may be incomplete: {result.incomplete}")
        return rendered, "", bool(result.incomplete)

    def _fetch_and_parse(self, url: str, links: str, timeout: Optional[float],
                         url_check: Optional[Callable[[str], Optional[str]]] = None) -> Page:
        reset_hidden()
        page = self._fetch_and_parse_inner(url, links, timeout, url_check)
        if hidden_removed():
            page.notes.append("[hidden characters removed] the page contained invisible characters "
                              "(tag characters, fillers, word joiners, bidi controls...) that were stripped")
        return page

    def _fetch_and_parse_inner(self, url: str, links: str, timeout: Optional[float],
                         url_check: Optional[Callable[[str], Optional[str]]] = None) -> Page:
        started = time.monotonic()
        kwargs = {"url_check": url_check} if url_check is not None else {}
        resp = self.fetcher.get(url, check_robots=self.config.respect_robots, timeout=timeout, **kwargs)
        head_text = decode_body(resp.body[:8192], resp.charset)
        kind = _sniff(resp, head_text)
        notes: List[str] = []  # server-written notes only; page-controlled values go in Page fields
        if resp.truncated:
            notes.append(f"response truncated at {len(resp.body):,} bytes (size cap)")
        if not resp.ok():
            text = decode_body(resp.body, resp.charset) if kind in ("html", "text") else ""
            hint = ""
            if _challenge(text):
                hint = " — the site serves a bot challenge (needs a real browser, e.g. Playwright MCP)"
            elif resp.status in (401, 403):
                hint = " — the site refuses automated clients or requires login"
            elif resp.status == 429:
                hint = " — rate limited by the site; try later"
            raise FetchError("http", f"HTTP {resp.status} from {host_of(resp.final_url)}{hint}", resp.status)

        page = Page(url=url, final_url=resp.final_url, status=resp.status, content_type=_safe_ctype(resp.content_type),
                    kind=kind, text="", notes=notes, truncated=resp.truncated)
        server_lm = parse_date(resp.headers.get("last-modified"))
        page.server_modified = server_lm.isoformat() if server_lm else ""
        if kind == "pdf":
            extracted = extract_pdf(resp.body)
            if extracted:
                page.text = clean(extracted.text)
                notes.append("PDF text extracted with a minimal parser; layout, tables and some characters may be lost")
                if not extracted.page_order:
                    notes.append("the PDF's page tree could not be followed; text is in file order, "
                                 "which may differ from page order")
                if extracted.truncated:
                    notes.append("PDF truncated: the document is too large or complex for the built-in parser's "
                                 "limits; text after some point is missing")
                page.title = collapse_ws(clean(extracted.title))[:200]
                for attr, value in (("published", extracted.created), ("modified", extracted.modified)):
                    dt = parse_date(value)
                    setattr(page, attr, dt.isoformat() if dt else "")
            else:
                page.text = ""
                notes.append(
                    "PDF text could not be decoded reliably with the built-in parser "
                    "(embedded font encodings, scans or encryption). Try an HTML version of the document "
                    "(e.g. arxiv.org/abs/... instead of /pdf/...)."
                )
            if not page.title:  # the file name, without the query string
                name = urlsplit(resp.final_url).path.rstrip("/").rsplit("/", 1)[-1]
                page.title = collapse_ws(clean(unquote(name, errors="replace")))[:200] or host_of(resp.final_url)
            return page
        if kind == "binary":
            notes.append(f"binary content ({page.content_type}, {len(resp.body):,} bytes) is not readable as text")
            return page

        text = decode_body(resp.body, resp.charset)
        if kind == "html":
            challenged = _challenge(text) and len(text) < 60000
            if challenged:
                notes.append("the site served a bot-challenge page; content is probably missing (needs a real browser)")
            ex = extract_html(text, resp.final_url, links=links, headers=resp.headers)
            scoped = url_check is not None  # a domain scope is active: a browser could navigate out of it
            js_note = (_JS_NOTE if self.renderer is None else _JS_NOTE_AUTO) if _needs_js(text, ex.markdown) else ""
            if self.renderer is not None and not challenged and looks_js_rendered(text, ex.markdown):
                # Only app shells get here; every other page takes the path above and nothing else.
                if scoped:
                    js_note = _JS_NOTE_SCOPED
                else:
                    remaining = (timeout or self.config.timeout) - (time.monotonic() - started)
                    ex, js_note, failed = self._render(resp.final_url, ex, links, resp.headers, remaining, notes, text)
                    page._volatile = failed  # type: ignore[attr-defined]
            _fill_html(page, ex)
            notes.extend(ex.notes)
            if js_note:
                notes.append(js_note)
        elif kind == "feed":
            page.text = _format_feed(text) or clean(text)
            m = re.search(r"<title[^>]*>(.*?)</title>", text[:5000], re.IGNORECASE | re.DOTALL)
            page.title = _feed_title(m.group(1)) if m else ""
        elif kind == "json":
            try:
                data = json.loads(text)
                page.text = clean(json.dumps(data, indent=1, ensure_ascii=False)) if len(text) < 2_000_000 else clean(text)
            except ValueError:
                page.text = clean(text)
                notes.append("body is not valid JSON; shown as text")
            except RecursionError:
                page.text = clean(text)
                notes.append("JSON is nested too deeply to pretty-print; shown as text")
        else:
            page.text = clean(text)
        if not page.text.strip() and kind == "html":
            notes.append("no readable text found on the page")
        return page
