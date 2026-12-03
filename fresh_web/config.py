"""Configuration, read once from environment variables into an immutable object."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import FrozenSet, Mapping, Optional, Tuple

from . import __version__, vobank_conf

# The variables the family profile's [fresh-web] section may set (key = name without FRESH_WEB_, lower case), and those
# that can weaken safety (honoured only from a file no one else can write). API keys are secrets: environment only.
PROFILE_KEYS = frozenset("FRESH_WEB_" + k for k in """TIMEOUT MAX_BYTES MAX_REDIRECTS ALLOW_PRIVATE ROBOTS CACHE CACHE_DIR
    CACHE_MAX_MB READ_TTL SEARCH_TTL HOST_INTERVAL USER_AGENT REGION WIKI_LANG BACKENDS DISABLE_BACKENDS SEARXNG_URL
    FLAG_INJECTION LOG_LEVEL RENDER BROWSER RENDER_MAX_MEM_MB""".split())
PROFILE_WEAKENING = frozenset({"FRESH_WEB_ALLOW_PRIVATE", "FRESH_WEB_ROBOTS", "FRESH_WEB_FLAG_INJECTION",
                               "FRESH_WEB_BROWSER", "FRESH_WEB_SEARXNG_URL"})

DEFAULT_USER_AGENT = f"fresh-web/{__version__} (+https://github.com/Vobank/fresh-web)"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name, "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    return default


def _float(env: Mapping[str, str], name: str, default: float, lo: float, hi: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return min(max(value, lo), hi)


def _int(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    return int(_float(env, name, float(default), float(lo), float(hi)))


def _names(env: Mapping[str, str], name: str) -> FrozenSet[str]:
    raw = env.get(name, "")
    return frozenset(p.strip().lower() for p in raw.split(",") if p.strip())


def _render_mode(env: Mapping[str, str]) -> str:
    raw = env.get("FRESH_WEB_RENDER", "").strip().lower()
    return "off" if raw == "off" or raw in _FALSE else "auto"


def _render_mem(env: Mapping[str, str]) -> int:
    """FRESH_WEB_RENDER_MAX_MEM_MB: 0 turns the cap off; any other value is at least 256 (a browser needs that much
    to start)."""
    value = _int(env, "FRESH_WEB_RENDER_MAX_MEM_MB", 2048, 0, 1_048_576)
    return value and max(256, value)


NO_REGION = "wt-wt"  # DuckDuckGo's "no region"; Bing, news and Accept-Language then use plain en-US
_LOCALE = re.compile(r"([a-z]{2,3})(?:-[a-z]{4})?(?:-([a-z]{2}|[0-9]{3}))?(?:-[a-z0-9]{1,8})*")
# Country for a bare language ("de" -> de-DE), for the languages the search engines have a market for.
_COUNTRY_OF = {"en": "US", "de": "DE", "fr": "FR", "es": "ES", "pt": "BR", "it": "IT", "pl": "PL", "tr": "TR",
               "ru": "RU", "uk": "UA", "ja": "JP", "ko": "KR", "zh": "CN", "nl": "NL", "sv": "SE", "da": "DK",
               "fi": "FI", "nb": "NO", "no": "NO", "cs": "CZ", "el": "GR", "he": "IL", "ar": "SA", "th": "TH",
               "vi": "VN", "id": "ID", "hu": "HU", "ro": "RO", "bg": "BG"}


def parse_region(raw: str) -> Tuple[str, bool, str]:
    """FRESH_WEB_REGION as (region, auto, note). "de_DE" is "de-DE", "zh-Hant-TW" is "zh-TW" (language and
    country kept), a bare known language gets its country ("de" -> "de-DE"), "wt-wt" stays DuckDuckGo's
    no-region. Empty or "auto" is auto; anything else unusable is auto too, with a note that doctor prints."""
    value = raw.strip().replace("_", "-")
    low = value.lower()
    if low in ("", "auto"):
        return "en-US", True, ""
    if low == NO_REGION:
        return NO_REGION, False, ""
    m = _LOCALE.fullmatch(low)
    if m:
        lang, country = m.group(1), m.group(2) or _COUNTRY_OF.get(m.group(1), "")
        if country:
            return f"{lang}-{country.upper()}", False, ""
    return "en-US", True, (f"FRESH_WEB_REGION={value[:40]!r} is not a locale such as de-DE (or auto, or wt-wt); "
                           "using auto")


def default_cache_dir(env: Mapping[str, str]) -> Path:
    """Per-user cache directory following platform conventions."""
    if sys.platform.startswith("win"):
        base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "fresh-web" / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "fresh-web"
    base = env.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "fresh-web"


@dataclass(frozen=True)
class Config:
    """All tunables. Construct with :meth:`from_env` or directly in tests."""

    timeout: float = 15.0
    max_bytes: int = 5_000_000
    max_redirects: int = 5
    allow_private: bool = False
    respect_robots: bool = True
    cache_enabled: bool = True
    cache_dir: Optional[Path] = None
    cache_max_mb: int = 200
    read_ttl: int = 3600
    search_ttl: int = 900
    host_interval: float = 1.0
    user_agent: str = DEFAULT_USER_AGENT
    region: str = "en-US"
    # True when no region is configured (FRESH_WEB_REGION unset or "auto"): each query is then searched in the
    # region of its own language when that is clear (search/locale.py), and in ``region`` otherwise.
    region_auto: bool = True
    region_note: str = ""  # why a configured FRESH_WEB_REGION was not usable (printed by doctor)
    wiki_lang: str = "en"
    enabled_backends: FrozenSet[str] = field(default_factory=frozenset)
    disabled_backends: FrozenSet[str] = field(default_factory=frozenset)
    brave_api_key: str = ""
    tavily_api_key: str = ""
    searxng_url: str = ""
    flag_injection: bool = True
    log_level: str = "WARNING"
    render: str = "auto"  # "auto": re-render JS-only pages with a local headless browser; "off"
    browser: str = ""  # explicit browser binary (FRESH_WEB_BROWSER); empty = discover
    render_max_mem_mb: int = 2048  # commit limit of one render's process tree (Windows job); 0 = none
    # From the family profile (vobank.conf, see vobank_conf.py): where it is, the variables it set (name, "vobank.conf:3")
    # and what it ignored. Shown by doctor only.
    profile_path: str = ""
    profile_sources: Tuple[Tuple[str, str], ...] = ()
    profile_notes: Tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None, profile: Optional["vobank_conf.Profile"] = None) -> "Config":
        """The configuration from environment variables over the family profile (vobank.conf) over the defaults.
        With *env* given (tests) the profile is read only when *profile* is given too."""
        if env is None:
            env = os.environ
            if profile is None:
                profile = vobank_conf.load("fresh-web", "FRESH_WEB_", PROFILE_KEYS, PROFILE_WEAKENING, env)
        prof = profile or vobank_conf.Profile()
        own = prof.from_file(env)  # what the file decides: an environment variable that is set always wins
        env = prof.merged(env)
        cache_dir_raw = env.get("FRESH_WEB_CACHE_DIR", "").strip()
        region, region_auto, region_note = parse_region(env.get("FRESH_WEB_REGION", ""))
        language_region = "en-US" if region == NO_REGION else region
        return cls(
            timeout=_float(env, "FRESH_WEB_TIMEOUT", 15.0, 2.0, 120.0),
            max_bytes=_int(env, "FRESH_WEB_MAX_BYTES", 5_000_000, 50_000, 50_000_000),
            max_redirects=_int(env, "FRESH_WEB_MAX_REDIRECTS", 5, 0, 20),
            allow_private=_bool(env, "FRESH_WEB_ALLOW_PRIVATE", False),
            respect_robots=env.get("FRESH_WEB_ROBOTS", "respect").strip().lower() != "ignore",
            cache_enabled=_bool(env, "FRESH_WEB_CACHE", True),
            cache_dir=Path(cache_dir_raw).expanduser() if cache_dir_raw else default_cache_dir(env),
            cache_max_mb=_int(env, "FRESH_WEB_CACHE_MAX_MB", 200, 1, 100_000),
            read_ttl=_int(env, "FRESH_WEB_READ_TTL", 3600, 0, 30 * 86400),
            search_ttl=_int(env, "FRESH_WEB_SEARCH_TTL", 900, 0, 7 * 86400),
            host_interval=_float(env, "FRESH_WEB_HOST_INTERVAL", 1.0, 0.0, 30.0),
            user_agent=env.get("FRESH_WEB_USER_AGENT", "").strip() or DEFAULT_USER_AGENT,
            region=region,
            region_auto=region_auto,
            region_note=region_note,
            wiki_lang=(env.get("FRESH_WEB_WIKI_LANG", "").strip() or language_region.split("-")[0] or "en").lower(),
            enabled_backends=_names(env, "FRESH_WEB_BACKENDS"),
            disabled_backends=_names(env, "FRESH_WEB_DISABLE_BACKENDS"),
            brave_api_key=env.get("BRAVE_API_KEY", "").strip(),
            tavily_api_key=env.get("TAVILY_API_KEY", "").strip(),
            searxng_url=(env.get("FRESH_WEB_SEARXNG_URL", "") or env.get("SEARXNG_URL", "")).strip().rstrip("/"),
            flag_injection=_bool(env, "FRESH_WEB_FLAG_INJECTION", True),
            log_level=(env.get("FRESH_WEB_LOG_LEVEL", "").strip() or "WARNING").upper(),
            render=_render_mode(env),
            browser=env.get("FRESH_WEB_BROWSER", "").strip().strip('"'),
            render_max_mem_mb=_render_mem(env),
            profile_path=str(prof.path or ""),
            profile_sources=tuple(sorted(own.items())),
            profile_notes=tuple(prof.notes),
        )

    @property
    def language_region(self) -> str:
        """The region as a language locale (Accept-Language, browser language): wt-wt has none, so en-US."""
        return "en-US" if self.region == NO_REGION else self.region

    def backend_enabled(self, name: str) -> bool:
        name = name.lower()
        if name in self.disabled_backends:
            return False
        return not self.enabled_backends or name in self.enabled_backends
