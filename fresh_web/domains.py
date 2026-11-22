"""Domain scoping for searches: include_domains / exclude_domains.

A domain matches itself and its subdomains ("python.org" matches "docs.python.org", never
"evilpython.org"). Domains and result hosts are compared in their ASCII (punycode) form, so "bücher.de",
"BÜCHER.de" and "xn--bcher-kva.de" are the same site. Exclusion wins over inclusion.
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


def _idn_to_ascii(host: str) -> str:
    """ASCII form of a lower-cased host as IDNA2008 writes it: each non-ASCII label NFC-normalised and
    punycoded as it is, so "straße.de" stays apart from "strasse.de" and Greek final "ς" from "σ" (Python's
    "idna" codec is IDNA2003, which maps them together). Raises UnicodeError for a label with characters a
    host name cannot have, among them the invisible joiners ZWJ and ZWNJ, which IDNA2003 silently deleted."""
    host = unicodedata.normalize("NFC", host.translate(_DOTS))
    labels = []
    for label in host.split("."):
        if not label.isascii():
            if not all(c == "-" or unicodedata.category(c)[0] in "LM" or unicodedata.category(c) == "Nd"
                       for c in label):
                raise UnicodeError(f"invalid character in host label {label!r}")
            label = "xn--" + label.encode("punycode").decode("ascii")
        labels.append(label)
    return ".".join(labels)


def to_ascii(host: str) -> str:
    """Lower-case ASCII (punycode) form of a host name; the input unchanged in lower case when it is not
    a valid internationalised name. A trailing dot is dropped."""
    host = (host or "").strip().lower()
    if not host.isascii():
        try:
            host = _idn_to_ascii(host)
        except UnicodeError:
            pass
    return host.rstrip(".")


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
        except UnicodeError:
            visible = "".join(c if unicodedata.category(c)[0] not in "CZ" else f"\\u{ord(c):04x}" for c in shown)
            raise ValueError(f"'{name}' entry '{visible}' is not a valid hostname (it has characters a hostname "
                             "cannot contain, such as invisible joiners)") from None
    host = host.rstrip(".")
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

    def __post_init__(self) -> None:
        include = _collapse(self.include)
        exclude = _collapse(self.exclude)
        object.__setattr__(self, "include", include)
        object.__setattr__(self, "exclude", exclude)
        object.__setattr__(self, "effective", tuple(d for d in include if not any(host_matches(d, x) for x in exclude)))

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
        host = to_ascii(host)
        if not host:
            return not self.include
        if any(host_matches(host, d) for d in self.exclude):
            return False
        return not self.include or any(host_matches(host, d) for d in self.include)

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

__all__ = ["MAX_DOMAINS", "SITE_QUERY_BUDGET", "DomainScope", "NO_SCOPE", "host_matches", "normalize_domain",
           "parse_domains", "to_ascii"]
