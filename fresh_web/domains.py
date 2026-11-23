"""Domain scoping for searches: include_domains / exclude_domains.

A domain matches itself and its subdomains ("python.org" matches "docs.python.org", never
"evilpython.org"). Domains and result hosts are compared in their ASCII (punycode) form, so "bücher.de",
"BÜCHER.de" and "xn--bcher-kva.de" are the same site. Exclusion wins over inclusion. The fetcher connects to
the same ASCII form (host_to_ascii), so a host that passed the scope check is the host that is contacted.
"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

MAX_DOMAINS = 10
# Engines that take only one site: per query ("single") get one query per included domain, up to this
# many; with more domains they get one unscoped query and the results are post-filtered.
SITE_QUERY_BUDGET = 3

_LABEL = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")
# Dotted IPv4 (also shortened or with an all-numeric last label, which no real top-level domain has).
_IP_LITERAL = re.compile(r"[0-9.]+|.*\.[0-9]+")


def _is_ipv6(value: str) -> bool:
    try:
        ipaddress.IPv6Address(value.strip("[]").partition("%")[0])
    except ValueError:
        return False
    return True


# Full stops that browsers read as a dot in host names (ideographic, full-width, half-width).
_DOTS = str.maketrans({"。": ".", "．": ".", "｡": "."})


_ASCII_LABEL_BAD = re.compile(r"[^a-z0-9_-]")


class HostCharError(UnicodeError):
    """A host label has a character a host name cannot have (*char*)."""

    def __init__(self, char: str, why: str = "which a hostname cannot contain") -> None:
        super().__init__(f"invalid character {char_name(char)} in host name")
        self.char = char
        self.why = why


def char_name(c: str) -> str:
    """A character as an error message names it: "U+00AD (soft hyphen)"."""
    name = unicodedata.name(c, "")
    return f"U+{ord(c):04X}" + (f" ({name.lower()})" if name else "")


# Kana-block characters of no script (Common or Inherited, RFC 5892 A.7 counts only Hiragana, Katakana and Han):
# the middle dot itself, the long-vowel mark, the double hyphen and the voicing marks.
_KANA_COMMON = frozenset("\u30fb\u30fc\u30a0\u3099\u309a\u309b\u309c")


def _kana_or_han(c: str) -> bool:
    return (("぀" <= c <= "ヿ" and c not in _KANA_COMMON) or "㐀" <= c <= "䶿" or "一" <= c <= "鿿"
            or "豈" <= c <= "﫿" or "\U00020000" <= c <= "\U0003ffff")


def _contexto(label: str, i: int) -> bool:
    """Whether label[i], one of the punctuation marks IDNA2008 allows only in context (CONTEXTO, RFC 5892
    appendix A), is in that context: the middle dot between two l's (Catalan "il·lustració"), the Greek keraia
    before a Greek letter, the Hebrew geresh and gershayim after a Hebrew letter, the katakana middle dot in a
    label with a hiragana, katakana or Han character ("ハロー・ワールド"; the long-vowel mark is none: "ー・ー")."""
    c = label[i]
    if c == "·":
        return 0 < i < len(label) - 1 and label[i - 1] == "l" and label[i + 1] == "l"
    if c == "͵":
        return i + 1 < len(label) and unicodedata.name(label[i + 1], "").startswith("GREEK")
    if c in "׳״":
        return i > 0 and unicodedata.name(label[i - 1], "").startswith("HEBREW")
    if c == "・":
        return any(_kana_or_han(x) for x in label)
    return False


def _digits_mixed(label: str) -> Optional[str]:
    """The first Arabic-Indic or extended Arabic-Indic digit of a *label* that has both, which RFC 5892 A.8 and
    A.9 forbid ("١" next to "۲"), else None."""
    arabic = re.search("[\u0660-\u0669]", label)
    extended = re.search("[\u06f0-\u06f9]", label)
    if arabic and extended:
        return min(arabic, extended, key=lambda m: m.start()).group()
    return None


def _idn_to_ascii(host: str) -> str:
    """ASCII form of a host as IDNA2008 (with the UTS #46 mapping browsers apply) writes it: compatibility
    forms are mapped first, as browsers do (full-width "ｅxample.com" is example.com, "ﬁ" is "fi"), then each
    non-ASCII label is lower-cased, NFC-normalised and punycoded as it is, so "straße.de" stays apart from
    "strasse.de" and Greek final "ς" from "σ" (Python's "idna" codec is IDNA2003, which maps them together).
    Raises HostCharError for a label with a character a host name cannot have, among them the soft hyphen and
    the invisible joiners ZWJ and ZWNJ, which IDNA2003 silently deleted, and for Arabic-Indic digits mixed with
    extended Arabic-Indic ones (RFC 5892 A.8, A.9); the middle dots IDNA2008 allows in context are kept (see
    _contexto)."""
    host = unicodedata.normalize("NFKC", host.translate(_DOTS)).lower()
    host = unicodedata.normalize("NFC", host.translate(_DOTS))
    labels = []
    for label in host.split("."):
        if label.isascii():
            bad = _ASCII_LABEL_BAD.search(label)
            if bad:
                raise HostCharError(bad.group())
        else:
            for i, c in enumerate(label):
                if not (c == "-" or unicodedata.category(c)[0] in "LM" or unicodedata.category(c) == "Nd"
                        or _contexto(label, i)):
                    raise HostCharError(c)
            mixed = _digits_mixed(label)
            if mixed:
                raise HostCharError(mixed, "which cannot be mixed with the other kind of Arabic-Indic digits")
            label = "xn--" + label.encode("punycode").decode("ascii")
        labels.append(label)
    return ".".join(labels)


def _visible(text: str) -> str:
    """*text* with invisible and control characters written as \\uXXXX, for an error message."""
    return "".join(c if unicodedata.category(c)[0] not in "CZ" else f"\\u{ord(c):04x}" for c in text)


def host_to_ascii(host: str) -> str:
    """The ASCII host name to connect to for a URL's host (lower case): the same form the domain scope compares
    (see to_ascii), so that the host that was checked is the host that is contacted. A trailing dot is dropped,
    as browsers drop it for SNI and the certificate check: "https://example.com./" is example.com (with the dot,
    the certificate for example.com does not match). Raises ValueError with a message for the model when the host
    has a character a host name cannot contain (a soft hyphen, an invisible joiner, a symbol), naming it,
    instead of letting Python's IDNA2003 codec delete or map it, or an empty label ("example.com..")."""
    host = (host or "").strip().lower()
    out = host
    if host.isascii():
        # The label check runs on all-ASCII hosts too (review #29): a backslash, "%" or another symbol is not part
        # of a host name. An IPv6 address ("::1", "fe80::1%eth0") is left to the address check.
        if not _is_ipv6(host):
            for label in host.split("."):
                bad = _ASCII_LABEL_BAD.search(label)
                if bad:
                    raise ValueError(f"host '{_visible(host[:80])}' is not a valid hostname: it has "
                                     f"{char_name(bad.group())}, which a hostname cannot contain")
    else:
        try:
            out = _idn_to_ascii(host)
        except HostCharError as exc:
            raise ValueError(f"host '{_visible(host[:80])}' is not a valid hostname: it has {char_name(exc.char)}, "
                             f"{exc.why}") from None
        except UnicodeError:
            raise ValueError(f"host '{_visible(host[:80])}' is not a valid hostname") from None
        if len(out) > 253 or not all(len(label) <= 63 for label in out.split(".")):
            raise ValueError(f"host '{_visible(host[:80])}' is not a valid hostname: it is too long")
    out = _strip_root(out)
    if out and "" in out.split("."):
        raise ValueError(f"host '{_visible(host[:80])}' is not a valid hostname: it has an empty label")
    return out


def _strip_root(host: str) -> str:
    """*host* without one trailing dot (the root): a second one is an empty label, kept for the caller to reject."""
    return host[:-1] if host.endswith(".") else host


def _idna2003(host: str) -> Optional[str]:
    """The ASCII form Python's own "idna" codec (IDNA2003, as http.client and getaddrinfo use it) gives a
    non-ASCII host, or None when it cannot encode it."""
    try:
        return _strip_root(host.encode("idna").decode("ascii").lower())
    except (UnicodeError, ValueError):
        return None


def _domain_idna2003(domain: str) -> Optional[str]:
    """A normalised (punycode) domain as Python's IDNA2003 codec writes its Unicode form, or None when it has
    no punycode label or cannot be converted."""
    if "xn--" not in domain:
        return None
    try:
        unicode = ".".join(lb[4:].encode("ascii").decode("punycode") if lb.startswith("xn--") else lb
                           for lb in domain.split("."))
    except (UnicodeError, ValueError):
        return None
    return _idna2003(unicode)


def to_ascii(host: str) -> str:
    """Lower-case ASCII (punycode) form of a host name; the input unchanged in lower case when it is not
    a valid internationalised name. A trailing dot is dropped."""
    host = (host or "").strip().lower()
    if not host.isascii():
        try:
            host = _idn_to_ascii(host)
        except UnicodeError:
            pass
    return _strip_root(host)


def normalize_domain(value: Any, name: str = "domain") -> str:
    """Validate one domain and return its matching form, or raise ValueError with a message for the model."""
    if not isinstance(value, str):
        raise ValueError(f"'{name}' entries must be strings")
    raw = value.strip()
    shown = raw[:80]
    if not raw:
        raise ValueError(f"'{name}' entries must not be empty")
    if "://" in raw or raw.startswith("//"):
        raise ValueError(f"'{name}' entry '{shown}' must be a plain hostname like python.org, without a scheme")
    if "*" in raw:
        raise ValueError(f"'{name}' entry '{shown}': no wildcards needed, a domain already matches its subdomains")
    ip = f"'{name}' entry '{shown}' is an IP address; domain scoping takes hostnames like python.org"
    if ":" in raw and _is_ipv6(raw):
        raise ValueError(ip)
    if any(c in raw for c in "/?#@:") or any(c.isspace() for c in raw):
        raise ValueError(f"'{name}' entry '{shown}' must be a plain hostname like python.org (no path, port or spaces)")
    host = raw.lower()
    if not host.isascii():
        try:
            host = _idn_to_ascii(host)
        except UnicodeError as exc:
            what = (f": it has {char_name(exc.char)}, {exc.why}"
                    if isinstance(exc, HostCharError) else "")
            raise ValueError(f"'{name}' entry '{_visible(shown)}' is not a valid hostname{what}") from None
    host = _strip_root(host)
    if _IP_LITERAL.fullmatch(host):
        raise ValueError(ip)
    if host.startswith("www.") and host.count(".") >= 2:
        host = host[4:]  # the same site; results from www.example.com still match example.com
    labels = host.split(".")
    if len(host) > 253 or len(labels) < 2 or not all(_LABEL.fullmatch(lb) for lb in labels):
        raise ValueError(f"'{name}' entry '{shown}' is not a valid hostname (expected something like python.org)")
    return host


def parse_domains(value: Any, name: str) -> Tuple[str, ...]:
    """A tool argument (list of hostnames; a comma-separated string is accepted too) as a tuple of
    distinct normalised domains."""
    if value is None:
        return ()
    if isinstance(value, str):
        value = [part for part in re.split(r"[,\s]+", value) if part]
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"'{name}' must be an array of hostnames like [\"python.org\"]")
    if len(value) > MAX_DOMAINS:
        raise ValueError(f"'{name}' accepts at most {MAX_DOMAINS} domains (got {len(value)})")
    return tuple(dict.fromkeys(normalize_domain(v, name) for v in value))


def host_matches(host: str, domain: str) -> bool:
    """True when *host* is *domain* or one of its subdomains (both compared in ASCII form)."""
    host = to_ascii(host)
    return bool(host) and (host == domain or host.endswith("." + domain))


def _collapse(domains: Iterable[str]) -> Tuple[str, ...]:
    """Drop entries that are subdomains of another entry ("docs.python.org" next to "python.org")."""
    items = list(dict.fromkeys(domains))
    return tuple(d for d in items if not any(d != o and d.endswith("." + o) for o in items))


@dataclass(frozen=True)
class DomainScope:
    include: Tuple[str, ...] = ()
    exclude: Tuple[str, ...] = ()
    # Included domains that are not wholly excluded: the ones a query can be scoped to.
    effective: Tuple[str, ...] = field(init=False, default=())
    # The included domains also as Python's IDNA2003 codec spells them ("xn--strae-oqa.de" → strasse.de), for
    # the IDNA2003 spelling of a host (see allows_host).
    _include_idna2003: Tuple[str, ...] = field(init=False, default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        include = _collapse(self.include)
        exclude = _collapse(self.exclude)
        object.__setattr__(self, "include", include)
        object.__setattr__(self, "exclude", exclude)
        object.__setattr__(self, "effective", tuple(d for d in include if not any(host_matches(d, x) for x in exclude)))
        object.__setattr__(self, "_include_idna2003",
                           tuple(dict.fromkeys(include + tuple(filter(None, map(_domain_idna2003, include))))))

    @classmethod
    def of(cls, include: Optional[Sequence[str]] = None, exclude: Optional[Sequence[str]] = None) -> "DomainScope":
        """From already validated domains (or raw ones, which are validated here)."""
        return cls(tuple(normalize_domain(d, "include_domains") for d in include or ()),
                   tuple(normalize_domain(d, "exclude_domains") for d in exclude or ()))

    @property
    def active(self) -> bool:
        return bool(self.include or self.exclude)

    @property
    def impossible(self) -> bool:
        """Every included domain is excluded too: nothing can match."""
        return bool(self.include) and not self.effective

    def allows_host(self, host: str) -> bool:
        """Whether the scope allows *host*. A non-ASCII host is judged in both spellings, IDNA2008 (which the
        fetcher connects to) and Python's IDNA2003 codec ("ｅxample.com", "ex\\u00adample.com", "straße.de" →
        strasse.de): excluded when either is excluded, included only when both are included (the IDNA2003
        spelling compared with the included domains' own IDNA2003 spelling, so straße.de is in its own scope)."""
        raw = (host or "").strip().lower()
        primary = to_ascii(raw)
        if "" in primary.split("."):  # an empty label ("example.com.."): no host the fetcher would contact
            return not self.include
        old = None if raw.isascii() else _idna2003(raw)
        forms = [f for f in (primary, old) if f]
        if not forms:
            return not self.include
        if any(host_matches(f, d) for f in forms for d in self.exclude):
            return False
        if not self.include:
            return True
        return (any(host_matches(primary, d) for d in self.include)
                and (old is None or any(host_matches(old, d) for d in self._include_idna2003)))

    def allows(self, result: Any) -> bool:
        """For a URL string or a SearchResult; a Google News redirect is judged by its publisher."""
        url = result if isinstance(result, str) else result.url
        extra = {} if isinstance(result, str) else (getattr(result, "extra", None) or {})
        if extra.get("redirect") and extra.get("publisher_url"):
            url = extra["publisher_url"]
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        return self.allows_host(host)

    def filter(self, results: Sequence[Any]) -> Tuple[List[Any], int]:
        """(results the scope allows, how many were dropped)."""
        if not self.active:
            return list(results), 0
        kept = [r for r in results if self.allows(r)]
        return kept, len(results) - len(kept)

    def queries(self, query: str, style: str, budget: int = SITE_QUERY_BUDGET) -> List[str]:
        """The query (or queries) to send to an engine with *style* of site: support:
        "" none (post-filter only), "single" (site: and -site:, one site per query), "or" (also
        "(site:a OR site:b)")."""
        if not style or not self.active:
            return [query]
        minus = "".join(f" -site:{d}" for d in self.exclude)
        sites = self.effective
        if not sites:
            return [query + minus]
        if len(sites) == 1:
            return [f"{query} site:{sites[0]}{minus}"]
        if style == "or":
            return [f"{query} (" + " OR ".join(f"site:{d}" for d in sites) + ")" + minus]
        if len(sites) <= budget:
            return [f"{query} site:{d}{minus}" for d in sites]
        return [query + minus]

    def describe(self) -> str:
        parts = []
        if self.include:
            parts.append("include " + ", ".join(self.include))
        if self.exclude:
            parts.append("exclude " + ", ".join(self.exclude))
        return " · ".join(parts)


NO_SCOPE = DomainScope()

__all__ = ["MAX_DOMAINS", "SITE_QUERY_BUDGET", "DomainScope", "NO_SCOPE", "host_matches", "host_to_ascii",
           "normalize_domain", "parse_domains", "to_ascii"]
