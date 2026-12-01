"""Safe HTTP client on top of :mod:`http.client`.

* http/https only, no embedded credentials
* every hop (including redirects) is resolved and checked by :class:`NetGuard`
* hard overall deadline: a watchdog shuts the socket down when it passes, so a server that
  trickles bytes (slow-loris) cannot hold a fetch open
* credentials and request bodies never follow a redirect to another origin
* per-host pacing, response and decompression size caps
* optional robots.txt check per hop
"""

from __future__ import annotations

import http.client
import logging
import re
import socket
import ssl
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from .config import Config
from .domains import host_to_ascii
from .netguard import BlockedAddressError, NetGuard
from .ratelimit import HostRateLimiter
from .urls import display_url

log = logging.getLogger("fresh_web.fetch")

_REDIRECTS = {301, 302, 303, 307, 308}
_CHUNK = 64 * 1024
_C0_AND_SPACE = "".join(chr(c) for c in range(0x21))
# Request headers that carry credentials: dropped when a redirect leaves the original origin.
_CREDENTIAL_HEADERS = {"authorization", "proxy-authorization", "cookie", "x-subscription-token", "x-api-key", "api-key"}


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
    """Return (scheme, ASCII host, port) or raise FetchError for unsupported URLs."""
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
    try:
        # The ASCII form the domain scope compares: http.client, the address check, SNI and the Host header all
        # get this name, never Python's IDNA2003 reading of it (which maps full-width letters and deletes soft
        # hyphens, so "ex\u00adample.com" would quietly reach example.com).
        host = host_to_ascii(host)
    except ValueError as exc:
        raise FetchError("invalid_url", str(exc)) from None
    if not host:  # "http://./"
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


_GZIP_FEED = 64 * 1024  # compressed bytes handed to zlib per call
_GZIP_MAX_MEMBERS = 1000  # real multi-member bodies have a handful; more is an attack
_NOT_NUL = re.compile(rb"[^\0]")


def _gunzip(data: bytes, limit: int, deadline: Optional[float] = None) -> bytes:
    """Decode a gzip body, including multi-member streams; at most *limit* bytes are produced.

    Linear in the input: zlib only ever sees a bounded window, so ``unused_data`` and
    ``unconsumed_tail`` never copy the whole remaining body (thousands of tiny members
    used to cost O(n^2)). Stops at *deadline* (monotonic) and after _GZIP_MAX_MEMBERS.
    """
    out = bytearray()
    view = memoryview(data)
    pos, members = 0, 0
    while len(out) < limit:
        nxt = _NOT_NUL.search(data, pos)  # zero padding between members is allowed
        if nxt is None:
            break
        pos = nxt.start()
        members += 1
        if members > _GZIP_MAX_MEMBERS:
            break
        if deadline is not None and time.monotonic() > deadline:
            raise FetchError("timeout", "timed out while decompressing the response body")
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        while True:
            window = view[pos:pos + _GZIP_FEED]
            if not window:
                break
            try:
                out += d.decompress(window, limit - len(out))
            except zlib.error:
                if members == 1:
                    raise
                return bytes(out)  # trailing garbage after a complete member
            if d.eof:
                pos += len(window) - len(d.unused_data)
                break
            consumed = len(window) - len(d.unconsumed_tail)
            pos += consumed
            if len(out) >= limit or consumed == 0:
                return bytes(out)
            if deadline is not None and time.monotonic() > deadline:
                raise FetchError("timeout", "timed out while decompressing the response body")
        if not d.eof:
            break  # truncated stream
    return bytes(out)


def _origin(url: str) -> Tuple[str, str, int]:
    scheme, host, port = validate_url(url)
    return scheme, host, port


class _Watchdog:
    """Shuts the connection's socket down at the deadline, whatever http.client is blocked in.

    Socket timeouts only bound a single recv(); a server sending one byte per second never
    trips them. The watchdog keeps a duplicate of the socket (shutdown acts on the connection,
    not on the descriptor, so it also interrupts a TLS socket wrapped around the original).
    """

    def __init__(self, deadline: float) -> None:
        self.fired = False
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._done = False
        self._timer = threading.Timer(max(0.0, deadline - time.monotonic()), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def attach(self, sock: socket.socket) -> None:
        with self._lock:
            if self._done:
                return
            try:
                self._sock = sock.dup()
            except OSError:
                self._sock = None
            if self.fired:
                self._shutdown()

    def _shutdown(self) -> None:
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _fire(self) -> None:
        with self._lock:
            if self._done:
                return
            self.fired = True
            self._shutdown()

    def cancel(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._done = True
            if self._sock is not None:
                self._sock.close()
                self._sock = None


def _inflate_deflate(data: bytes, limit: int) -> bytes:
    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            d = zlib.decompressobj(wbits)
            return d.decompress(data, limit)
        except zlib.error:
            continue
    raise FetchError("decode", "invalid deflate body")


def _network_error(host: str, exc: Exception) -> FetchError:
    if isinstance(exc, http.client.HTTPException):
        # Only the exception type: its message can echo bytes the server sent.
        return FetchError("network", f"{host}: HTTP protocol error ({type(exc).__name__})")
    if "timed out" in str(exc).lower():  # socket.timeout is an OSError subclass
        return FetchError("timeout", f"{host}: timed out")
    if isinstance(exc, ssl.SSLCertVerificationError):
        detail = str(getattr(exc, "verify_message", "") or getattr(exc, "reason", "") or exc)
        hint = ""
        if getattr(exc, "verify_code", 0) in (2, 20, 21) or "issuer" in detail.lower():
            # Two usual causes: the server sends an incomplete chain (browsers fetch the missing intermediate
            # themselves via AIA; Python's ssl does not), or the local trust store lacks the root (Windows
            # installs roots on demand, when a browser or other CryptoAPI client first needs one).
            hint = ("; either the server's certificate chain is incomplete (an intermediate certificate is "
                    "missing, which browsers repair on their own but Python does not), or this computer's trust "
                    "store lacks the root certificate (common on Windows, which installs root certificates on "
                    "demand; opening the site once in Edge or Chrome usually adds it)")
        return FetchError("tls", f"{host}: TLS certificate could not be verified ({detail}){hint}")
    if isinstance(exc, ssl.SSLError):
        return FetchError("tls", f"{host}: TLS error: {exc.reason or exc}")
    return FetchError("network", f"{host}: {exc}")



def _accept_language(region: str) -> str:
    """"de-DE" -> "de-DE,de;q=0.9,en;q=0.5"; an English region has no second "en"."""
    lang = region.split("-")[0]
    parts = [region] if lang == region else [region, f"{lang};q=0.9"]
    if lang.lower() != "en":
        parts.append("en;q=0.5")
    return ",".join(parts)


class Fetcher:
    def __init__(
        self,
        config: Config,
        limiter: Optional[HostRateLimiter] = None,
        guard: Optional[NetGuard] = None,
        robots_check: Optional[Callable[..., Optional[str]]] = None,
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
        url_check: Optional[Callable[[str], Optional[str]]] = None,
    ) -> Response:
        """Fetch *url*, following redirects. *url_check*, when given, is asked about every hop before anything
        is sent to it (or to its robots.txt): a reason string refuses the hop with FetchError("scope")."""
        cap = max_bytes or self.config.max_bytes
        budget = timeout or self.config.timeout
        deadline = time.monotonic() + budget
        current = url.strip()
        redirects: List[str] = []
        method = method.upper()
        send_headers: Dict[str, str] = dict(headers or {})
        first_origin = _origin(current)
        for _hop in range(self.config.max_redirects + 1):
            scheme, host, port = validate_url(current)
            if url_check is not None:
                reason = url_check(current)
                if reason:
                    raise FetchError("scope", reason)
            if check_robots and self.robots_check is not None:
                left = max(0.5, deadline - time.monotonic())
                # the robots.txt request's own redirect hops are held to the same scope (url_check)
                reason = (self.robots_check(current, left, url_check=url_check) if url_check is not None
                          else self.robots_check(current, left))
                if reason:
                    raise FetchError("robots", reason)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError("timeout", f"timed out after {budget:.0f}s")
            if pace and not self.limiter.acquire(host, max_wait=remaining):
                raise FetchError("rate_limited", f"per-host rate limit for {host} exceeds the time budget")
            status, resp_headers, body, truncated = self._one(
                scheme, host, port, current, method, data, send_headers, cap, deadline
            )
            location = resp_headers.get("location")
            if status in _REDIRECTS and location:
                # WHATWG URL parsing drops tabs and newlines (a folded Location header); spaces and
                # controls are percent-encoded so the URL stays one token wherever it is printed.
                nxt = display_url(urljoin(current, re.sub(r"[\t\r\n]", "", location).strip(_C0_AND_SPACE)))
                if status == 303 or (status in (301, 302) and method == "POST"):
                    method, data = "GET", None
                    send_headers = {k: v for k, v in send_headers.items()
                                    if k.lower() not in ("content-type", "content-length")}
                try:
                    cross = _origin(nxt) != first_origin
                except FetchError:
                    cross = True  # validated (and refused) at the top of the next hop
                if cross:
                    if data is not None:
                        raise FetchError("redirects", f"refusing to resend a {method} body to another origin "
                                                      f"after HTTP {status} (from {host})")
                    # Never forward API keys, tokens or cookies to a different origin (or to plain http).
                    send_headers = {k: v for k, v in send_headers.items() if k.lower() not in _CREDENTIAL_HEADERS}
                redirects.append(nxt)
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
        timeout = max(0.05, deadline - time.monotonic())
        conn: http.client.HTTPConnection
        if scheme == "https":
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        watchdog = _Watchdog(deadline)

        def connect(address, timeout=None, source_address=None):
            # Route the socket through the guard: resolve once, validate, dial that exact IP.
            remaining = max(0.05, deadline - time.monotonic())
            sock = self.guard.create_connection(address, min(timeout or remaining, remaining), source_address)
            watchdog.attach(sock)
            return sock

        conn._create_connection = connect  # type: ignore[attr-defined]
        req_headers = {
            "User-Agent": self.config.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.5",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": _accept_language(self.config.language_region),
            "Connection": "close",
        }
        req_headers.update(headers)
        if data is not None:
            req_headers.setdefault("Content-Length", str(len(data)))
        resp: Optional[http.client.HTTPResponse] = None
        try:
            conn.request(method, _request_target(url), body=data, headers=req_headers)
            resp = conn.getresponse()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            if status in _REDIRECTS and resp_headers.get("location"):
                return status, resp_headers, b"", False
            body, truncated = self._read_body(resp, resp_headers, cap, deadline)
            if watchdog.fired:  # the shutdown can look like a clean end of the body
                raise FetchError("timeout", f"{host}: timed out")
            return status, resp_headers, body, truncated
        except BlockedAddressError as exc:
            raise FetchError("blocked", str(exc)) from None
        except FetchError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if watchdog.fired:
                raise FetchError("timeout", f"{host}: timed out (no complete response before the deadline)") from None
            raise _network_error(host, exc) from None
        finally:
            watchdog.cancel()
            if resp is not None:
                resp.close()  # an aborted body read leaves the socket referenced by the response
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
                raise FetchError("timeout", "timed out while reading the response body")
            chunk = resp.read1(_CHUNK)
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
                out = _gunzip(raw, cap + 1, deadline)
        except zlib.error as exc:
            raise FetchError("decode", f"could not decompress body: {exc}") from None
        if len(out) > cap:
            return out[:cap], True
        return out, truncated
