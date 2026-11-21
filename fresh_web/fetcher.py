"""Safe HTTP client on top of :mod:`http.client`.

* http/https only, no embedded credentials
* every hop (including redirects) is resolved and checked by :class:`NetGuard`
* overall deadline, per-host pacing, response and decompression size caps
* optional robots.txt check per hop
"""

from __future__ import annotations

import http.client
import logging
import ssl
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from .config import Config
from .netguard import BlockedAddressError, NetGuard
from .ratelimit import HostRateLimiter

log = logging.getLogger("fresh_web.fetch")

_REDIRECTS = {301, 302, 303, 307, 308}
_CHUNK = 64 * 1024


class FetchError(Exception):
    """A fetch failed. ``kind`` is a short machine-friendly category."""

    def __init__(self, kind: str, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


@dataclass
class Response:
    url: str
    final_url: str
    status: int
    headers: Dict[str, str]
    body: bytes
    truncated: bool = False
    redirects: List[str] = field(default_factory=list)

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";", 1)[0].strip().lower()

    @property
    def charset(self) -> Optional[str]:
        for part in self.headers.get("content-type", "").split(";")[1:]:
            key, _, value = part.partition("=")
            if key.strip().lower() == "charset" and value.strip():
                return value.strip().strip("\"'").lower()
        return None

    def ok(self) -> bool:
        return 200 <= self.status < 300


def validate_url(url: str) -> Tuple[str, str, int]:
    """Return (scheme, host, port) or raise FetchError for unsupported URLs."""
    if not isinstance(url, str) or not url.strip():
        raise FetchError("invalid_url", "URL is empty")
    if len(url) > 8192:
        raise FetchError("invalid_url", "URL is too long")
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise FetchError("invalid_url", f"malformed URL: {exc}") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise FetchError("scheme", f"only http and https URLs are allowed (got '{scheme or 'none'}:')")
    if parts.username is not None or parts.password is not None:
        raise FetchError("invalid_url", "URLs with embedded credentials are not allowed")
    host = parts.hostname or ""
    if not host:
        raise FetchError("invalid_url", "URL has no host")
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def _request_target(url: str) -> str:
    parts = urlsplit(url)
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parts.query, safe="/%:@!$&'()*+,;=-._~?")
    return path + ("?" + query if query else "")


def _decoder(encoding: str):
    encoding = encoding.lower().strip()
    if encoding in ("gzip", "x-gzip"):
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if encoding == "deflate":
        return "deflate"
    return None


def _inflate_deflate(data: bytes, limit: int) -> bytes:
    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            d = zlib.decompressobj(wbits)
            return d.decompress(data, limit)
        except zlib.error:
            continue
    raise FetchError("decode", "invalid deflate body")


class Fetcher:
    def __init__(
        self,
        config: Config,
        limiter: Optional[HostRateLimiter] = None,
        guard: Optional[NetGuard] = None,
        robots_check: Optional[Callable[[str, float], Optional[str]]] = None,
    ) -> None:
        self.config = config
        self.limiter = limiter or HostRateLimiter(config.host_interval)
        self.guard = guard or NetGuard(config.allow_private)
        # Returns None if allowed, or a reason string if disallowed.
        self.robots_check = robots_check
        self._ssl = ssl.create_default_context()

    def request(
        self,
        url: str,
        *,
        method: str = "GET",
        data: Optional[bytes] = None,
        headers: Optional[Mapping[str, str]] = None,
        check_robots: bool = False,
        max_bytes: Optional[int] = None,
        timeout: Optional[float] = None,
        pace: bool = True,
    ) -> Response:
        cap = max_bytes or self.config.max_bytes
        budget = timeout or self.config.timeout
        deadline = time.monotonic() + budget
        current = url.strip()
        redirects: List[str] = []
        method = method.upper()
        for _hop in range(self.config.max_redirects + 1):
            scheme, host, port = validate_url(current)
            if check_robots and self.robots_check is not None:
                reason = self.robots_check(current, max(0.5, deadline - time.monotonic()))
                if reason:
                    raise FetchError("robots", reason)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError("timeout", f"timed out after {budget:.0f}s")
            if pace and not self.limiter.acquire(host, max_wait=remaining):
                raise FetchError("rate_limited", f"per-host rate limit for {host} exceeds the time budget")
            status, resp_headers, body, truncated = self._one(
                scheme, host, port, current, method, data, headers or {}, cap, deadline
            )
            location = resp_headers.get("location")
            if status in _REDIRECTS and location:
                nxt = urljoin(current, location.strip())
                redirects.append(nxt)
                if status == 303 or (status in (301, 302) and method == "POST"):
                    method, data = "GET", None
                current = nxt
                continue
            return Response(url, current, status, resp_headers, body, truncated, redirects)
        raise FetchError("redirects", f"too many redirects (>{self.config.max_redirects})")

    def get(self, url: str, **kwargs) -> Response:
        return self.request(url, **kwargs)

    def _one(
        self,
        scheme: str,
        host: str,
        port: int,
        url: str,
        method: str,
        data: Optional[bytes],
        headers: Mapping[str, str],
        cap: int,
        deadline: float,
    ) -> Tuple[int, Dict[str, str], bytes, bool]:
        timeout = max(0.5, deadline - time.monotonic())
        conn: http.client.HTTPConnection
        if scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        # Route the socket through the guard: resolve once, validate, dial that exact IP.
        conn._create_connection = self.guard.create_connection  # type: ignore[attr-defined]
        req_headers = {
            "User-Agent": self.config.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": f"{self.config.region},{self.config.region.split('-')[0]};q=0.9,en;q=0.5",
            "Connection": "close",
        }
        req_headers.update(headers)
        if data is not None:
            req_headers.setdefault("Content-Length", str(len(data)))
        try:
            conn.request(method, _request_target(url), body=data, headers=req_headers)
            resp = conn.getresponse()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            if status in _REDIRECTS and resp_headers.get("location"):
                return status, resp_headers, b"", False
            body, truncated = self._read_body(resp, resp_headers, cap, deadline)
            return status, resp_headers, body, truncated
        except BlockedAddressError as exc:
            raise FetchError("blocked", str(exc)) from None
        except FetchError:
            raise
        except (TimeoutError, OSError) as exc:  # socket.timeout is an OSError subclass
            if "timed out" in str(exc).lower():
                raise FetchError("timeout", f"{host}: timed out") from None
            if isinstance(exc, ssl.SSLError):
                raise FetchError("tls", f"{host}: TLS error: {exc.reason or exc}") from None
            raise FetchError("network", f"{host}: {exc}") from None
        except http.client.HTTPException as exc:
            raise FetchError("network", f"{host}: HTTP protocol error: {exc!r}") from None
        finally:
            conn.close()

    def _read_body(
        self,
        resp: http.client.HTTPResponse,
        headers: Mapping[str, str],
        cap: int,
        deadline: float,
    ) -> Tuple[bytes, bool]:
        encoding = headers.get("content-encoding", "")
        decoder = _decoder(encoding) if encoding else None
        raw_cap = cap if decoder is None else cap  # compressed bytes are capped too
        chunks: List[bytes] = []
        size = 0
        truncated = False
        while True:
            if time.monotonic() > deadline:
                truncated = True
                break
            chunk = resp.read(_CHUNK)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size >= raw_cap:
                truncated = True
                break
        raw = b"".join(chunks)
        if decoder is None:
            return raw[:cap], truncated or len(raw) > cap
        try:
            if decoder == "deflate":
                out = _inflate_deflate(raw, cap + 1)
            else:
                out = decoder.decompress(raw, cap + 1)
        except zlib.error as exc:
            raise FetchError("decode", f"could not decompress body: {exc}") from None
        if len(out) > cap:
            return out[:cap], True
        return out, truncated
