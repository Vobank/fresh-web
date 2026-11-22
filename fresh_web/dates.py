"""Lenient date parsing and compact, date-aware formatting."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}

_ISO_RE = re.compile(
    r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})"
    r"(?:[T\s](\d{1,2}):(\d{2})(?::(\d{2})(?:[.,]\d+)?)?)?"
    r"\s*(Z|z|UTC|GMT|[+-]\d{2}:?\d{2}|[+-]\d{2})?\s*$"
)
_ISO_COMPACT_RE = re.compile(r"^\s*(\d{4})(\d{2})(\d{2})(?:T?(\d{2})(\d{2})(\d{2})?)?(Z)?\s*$")
_SLASH_RE = re.compile(r"^\s*(\d{4})/(\d{1,2})/(\d{1,2})\b")
_MDY_RE = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")
_DMY_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")

MIN_YEAR = 1990


def _tz(token: Optional[str]) -> timezone:
    if not token or token.upper() in ("Z", "UTC", "GMT"):
        return timezone.utc
    sign = -1 if token[0] == "-" else 1
    digits = token[1:].replace(":", "")
    hours = int(digits[:2])
    minutes = int(digits[2:4]) if len(digits) >= 4 else 0
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _valid(dt: datetime, now: Optional[datetime] = None) -> Optional[datetime]:
    now = now or datetime.now(timezone.utc)
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)   # 0001-01-01+05:00 or 9999-12-31-05:00 overflow here
        if dt.year < MIN_YEAR or dt > now + timedelta(days=2):
            return None
    except (OverflowError, ValueError):
        return None
    return dt


def parse_date(value: object, now: Optional[datetime] = None) -> Optional[datetime]:
    """Parse many common date spellings into an aware UTC datetime, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return _valid(value, now)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return _valid(datetime.fromtimestamp(ts, tz=timezone.utc), now)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or len(s) > 100:
        return None
    if re.fullmatch(r"\d{10}(\d{3})?", s):
        return parse_date(int(s), now)
    try:
        m = _ISO_RE.match(s)
        if m:
            y, mo, d, hh, mm, ss, tz = m.groups()
            dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), tzinfo=_tz(tz))
            return _valid(dt, now)
        m = _ISO_COMPACT_RE.match(s)
        if m:
            y, mo, d, hh, mm, ss, _z = m.groups()
            dt = datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), tzinfo=timezone.utc)
            return _valid(dt, now)
    except ValueError:
        return None
    try:
        dt = parsedate_to_datetime(s)
        if dt is not None:
            return _valid(dt, now)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        m = _SLASH_RE.match(s)
        if m:
            return _valid(datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))), now)
        m = _MDY_RE.search(s)
        if m and m.group(1).lower() in _MONTHS:
            return _valid(datetime(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2))), now)
        m = _DMY_RE.search(s)
        if m and m.group(2).lower() in _MONTHS:
            return _valid(datetime(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1))), now)
    except ValueError:
        return None
    return None


def iso(dt: Optional[datetime]) -> str:
    """Compact ISO 8601 in UTC: date only at midnight, otherwise minutes precision."""
    if dt is None:
        return ""
    dt = dt.astimezone(timezone.utc)
    if (dt.hour, dt.minute, dt.second) == (0, 0, 0):
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%dT%H:%MZ")


def age(dt: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Human-friendly relative age, e.g. '3h ago', '2d ago', '5mo ago'."""
    if dt is None:
        return ""
    now = now or datetime.now(timezone.utc)
    seconds = (now - dt).total_seconds()
    if seconds < -300:
        return "in the future"
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    days = seconds / 86400
    if days < 45:
        return f"{int(days)}d ago"
    if days < 365 * 1.5:
        return f"{int(days // 30)}mo ago"
    return f"{days / 365:.0f}y ago"


FRESHNESS_DAYS = {"day": 1, "week": 7, "month": 31, "year": 366}


def freshness_window(freshness: str) -> Optional[timedelta]:
    days = FRESHNESS_DAYS.get(freshness)
    return timedelta(days=days) if days else None


_URL_DATE = re.compile(r"/((?:19|20)\d{2})[/-](0[1-9]|1[0-2])[/-](0[1-9]|[12]\d|3[01])(?=[/._-]|$)")
# A year folder holding a compact date of that year: Debian News /News/2025/20250809.
_URL_YEAR_COMPACT = re.compile(r"/((?:19|20)\d{2})/\1(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?=[/._-]|$)")


def date_from_url(url: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """A publication date written into the URL path, such as /2014/03/12/, /2014-03-12-title or /2014/20140312."""
    path = url.split("?", 1)[0].split("#", 1)[0]
    m = _URL_DATE.search(path) or _URL_YEAR_COMPACT.search(path)
    if not m:
        return None
    return parse_date("-".join(m.groups()), now)


def find_date_in_text(text: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """Find an explicit date near the start of a snippet ('Nov 19, 2026 ...')."""
    head = text[:80]
    m = re.search(r"\b\d{4}-\d{2}-\d{2}\b", head)
    if m:
        return parse_date(m.group(0), now)
    m = _MDY_RE.search(head) or _DMY_RE.search(head)
    if m:
        return parse_date(m.group(0), now)
    return None
