"""URL helpers: canonical form for de-duplication, safe absolutisation."""

from __future__ import annotations

import unicodedata
from typing import Optional
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

_TRACKING_PREFIXES = ("utm_", "mc_", "pk_", "hsa_", "_hs", "vero_")
_TRACKING_KEYS = {
    "fbclid", "gclid", "dclid", "gbraid", "wbraid", "msclkid", "yclid", "igshid", "si",
    "ref", "ref_src", "ref_url", "referrer", "ocid", "cmpid", "cmp", "smid",
    "partner", "spm", "share", "feature", "guccounter", "guce_referrer", "guce_referrer_sig",
    "_ga", "_gl", "rss", "taid", "ito", "mkt_tok", "s_kwcid", "trk", "trkcampaign",
}


def is_http_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def host_of(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def canonical(url: str) -> str:
    """Normalise a URL so that trivially different spellings compare equal."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return url.strip()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m.") and host.count(".") >= 2:
        host = host[2:]
    netloc = host
    if port and port not in (80, 443):
        netloc = f"{host}:{port}"
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_KEYS and not k.lower().startswith(_TRACKING_PREFIXES)
    ]
    query.sort()
    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    for suffix in ("/index.html", "/index.htm", "/index.php"):
        if path.endswith(suffix):
            path = path[: -len(suffix)] or "/"
    return urlunsplit(("https", netloc, path, urlencode(query), ""))


def absolutize(base: str, href: Optional[str]) -> Optional[str]:
    """Resolve *href* against *base*; return None for non-navigable links."""
    if not href:
        return None
    href = href.strip()
    if not href or href.startswith("#"):
        return None
    low = href[:12].lower()
    if low.startswith(("javascript:", "data:", "vbscript:", "about:", "blob:")):
        return None
    try:
        url = urljoin(base, href)
    except ValueError:
        return None
    if url.lower().startswith("mailto:"):
        return url
    return url if is_http_url(url) else None


def display_url(url: str) -> str:
    """A URL that is safe to print on one line.

    Whitespace, control and invisible characters, quotes and angle brackets are percent-encoded, so a
    page-controlled URL (a redirect target, a search result) cannot add lines, words or tags to the output.
    """
    out = []
    for ch in url or "":
        code = ord(ch)
        if 0x21 <= code < 0x7F:
            out.append(quote(ch, safe="") if ch in '"<>\\^`{|}' else ch)
        elif code >= 0xA0 and unicodedata.category(ch)[0] not in "CZ":
            out.append(ch)  # readable non-ASCII (IRIs)
        else:
            out.append(quote(ch, safe="", errors="replace"))
    return "".join(out)


def strip_fragment(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
