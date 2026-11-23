"""A short-lived local HTTP proxy that applies fresh-web's address policy to every browser connection.

The headless browser used for JavaScript rendering (see :mod:`fresh_web.render`) loads subresources, follows
redirects, runs fetch/XHR, opens iframes and websockets on its own. None of that goes through
:class:`fresh_web.fetcher.Fetcher`, so the browser is pointed at this proxy and the proxy is its only way out:

* bound to 127.0.0.1 on a random port, alive only for one render;
* ``CONNECT host:port`` (https, wss) and absolute-form plain-http requests only;
* every target goes through :class:`NetGuard`: the name is resolved once, every address must be public, and the
  socket connects to that checked address (no DNS-rebinding gap); refusals are answered with 403 and recorded;
* plain-http requests are rewritten to origin form with ``Connection: close`` (one request per connection, so a
  reused connection can never carry a request for another host to the first host's address);
* a byte budget, a connection cap and idle timeouts bound what one render can pull through it.
"""

from __future__ import annotations

import logging
import re
import select
import socket
import socketserver
import threading
import time
from typing import List, Optional, Set, Tuple
from urllib.parse import urlsplit

from .fetcher import FetchError, validate_url
from .netguard import BlockedAddressError, NetGuard

log = logging.getLogger("fresh_web.proxy")

_HEAD_LIMIT = 64 * 1024
_CHUNK = 64 * 1024
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,32}")
PROXY_MARKER = "fresh-web proxy:"  # starts every error page the proxy itself writes (see GuardProxy._handle)
_STATUS = re.compile(r"HTTP/1[.][01] ([0-9]{3})(?![0-9])")
_HOP_BY_HOP = {"connection", "proxy-connection", "keep-alive", "proxy-authorization", "proxy-authenticate", "te",
               "trailer", "upgrade"}


class _Refused(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


class _TooManyInterim(_Refused):
    def __init__(self) -> None:
        super().__init__(0, "too many interim responses")


def _read_head(sock: socket.socket, deadline: float) -> Tuple[bytes, bytes]:
    """Read up to the blank line ending an HTTP head; returns (head, bytes already read past it)."""
    buf = b""
    original = sock.gettimeout()
    try:
        while b"\r\n\r\n" not in buf:
            if len(buf) > _HEAD_LIMIT:
                raise _Refused(431, "request head too large")
            left = deadline - time.monotonic()
            if left <= 0:
                raise _Refused(408, "request head timed out")
            sock.settimeout(left)  # the deadline is the worst case, not deadline + one idle wait
            try:
                chunk = sock.recv(_CHUNK)
            except socket.timeout:
                raise _Refused(408, "request head timed out") from None
            if not chunk:
                raise _Refused(0, "client closed the connection")
            buf += chunk
    finally:
        sock.settimeout(original)
    head, _, rest = buf.partition(b"\r\n\r\n")
    return head, rest


def _parse_head(head: bytes) -> Tuple[str, str, List[Tuple[str, str]]]:
    try:
        text = head.decode("latin-1")
    except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes every byte
        raise _Refused(400, "undecodable request head") from None
    lines = text.split("\r\n")
    if any("\n" in ln or "\r" in ln for ln in lines):
        # A bare CR or LF inside a line is a smuggling vector: another parser may treat it as a line end.
        raise _Refused(400, "bare CR or LF in the request head")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not _TOKEN.fullmatch(parts[0]) or not parts[2].startswith("HTTP/1."):
        raise _Refused(400, "malformed request line")
    headers: List[Tuple[str, str]] = []
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not _TOKEN.fullmatch(name):
            raise _Refused(400, "malformed header line")
        headers.append((name, value.strip()))
    return parts[0].upper(), parts[1], headers


class GuardProxy:
    """``with GuardProxy(guard) as proxy:`` then point the browser at ``proxy.url``."""

    def __init__(self, guard: NetGuard, *, connect_timeout: float = 10.0, idle_timeout: float = 30.0,
                 byte_budget: int = 50_000_000, max_connections: int = 64) -> None:
        self.guard = guard
        self.connect_timeout = connect_timeout
        self.idle_timeout = idle_timeout
        self.byte_budget = byte_budget
        self.max_connections = max_connections
        self.refused: List[Tuple[str, str]] = []  # (target, reason)
        self.blocked = 0  # refusals because the address is not public (not malformed targets)
        self.allowed: List[str] = []
        self.requests: List[Tuple[str, int]] = []  # (host, port) of every well-formed request, in order
        # What came of each request: (host, port, path, status, origin). *path* is "" for CONNECT (a tunnel: its
        # content is not visible), *origin* is "proxy" when the proxy itself refused or failed it (status 403, 502,
        # ...) and "upstream" when the server answered (plain http: its real status; CONNECT: 200 once connected).
        self.outcomes: List[Tuple[str, int, str, int, str]] = []
        # (host, port, path) of every request the proxy accepted to handle, CONNECT with path "": together with
        # *outcomes* this tells which ones never got an answer (see unanswered).
        self.sent: List[Tuple[str, int, str]] = []
        self.bytes_relayed = 0
        self._lock = threading.Lock()
        self._sockets: Set[socket.socket] = set()
        self._active = 0
        self._stopped = threading.Event()
        self._server: Optional[socketserver.ThreadingTCPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port = 0

    # ------------------------------------------------------------------ lifecycle
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "GuardProxy":
        proxy = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:  # noqa: D401 - socketserver API
                proxy._handle(self.request)

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = False

            def handle_error(self, request, client_address) -> None:
                log.debug("proxy connection error", exc_info=True)

        self._server = Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1},
                                        name="fw-guard-proxy", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stopped.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        with self._lock:
            socks = list(self._sockets)
            self._sockets.clear()
        for s in socks:
            _close(s)
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def __enter__(self) -> "GuardProxy":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ------------------------------------------------------------------ bookkeeping
    def _track(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.add(sock)
        if self._stopped.is_set():
            _close(sock)

    def _untrack(self, sock: socket.socket) -> None:
        with self._lock:
            self._sockets.discard(sock)
        _close(sock)

    def _refuse(self, target: str, reason: str) -> None:
        with self._lock:
            if len(self.refused) < 1000:
                self.refused.append((target, reason))
        log.info("proxy refused %s: %s", target, reason)

    def _note_request(self, host: str, port: int) -> None:
        with self._lock:
            if len(self.requests) < 5000:
                self.requests.append((host.strip("[]").lower().rstrip("."), port))

    def _outcome(self, host: str, port: int, path: str, status: int, origin: str) -> None:
        with self._lock:
            if len(self.outcomes) < 5000:
                self.outcomes.append((host.strip("[]").lower().rstrip("."), port, path, status, origin))

    def _sent(self, host: str, port: int, path: str) -> None:
        with self._lock:
            if len(self.sent) < 5000:
                self.sent.append((host.strip("[]").lower().rstrip("."), port, path))

    def unanswered(self) -> List[Tuple[str, int, str]]:
        """Requests (host, port, path) that have no outcome yet: a CONNECT still being dialled, or a plain-http request
        whose response head has not arrived (a host that accepted the connection and never answered)."""
        with self._lock:
            left: dict = {}
            for key in ((h, p, path) for h, p, path, _s, _o in self.outcomes):
                left[key] = left.get(key, 0) - 1
            for key in self.sent:
                left[key] = left.get(key, 0) + 1
            return [key for key, n in left.items() for _ in range(max(0, n))]

    def _spend(self, n: int) -> bool:
        with self._lock:
            self.bytes_relayed += n
            return self.bytes_relayed <= self.byte_budget

    # ------------------------------------------------------------------ connections
    def _handle(self, client: socket.socket) -> None:
        with self._lock:
            self._active += 1
            busy = self._active > self.max_connections
        self._track(client)
        upstream: Optional[socket.socket] = None
        try:
            client.settimeout(self.idle_timeout)
            if busy:
                raise _Refused(503, "too many connections")
            head, rest = _read_head(client, time.monotonic() + self.idle_timeout)
            method, target, headers = _parse_head(head)
            if method == "CONNECT":
                host, port = self._connect_target(target)
                self._note_request(host, port)
                self._sent(host, port, "")
                upstream = self._dial(target, host, port)
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self._outcome(host, port, "", 200, "upstream")
                if rest and not self._send(upstream, rest):
                    return
                self._relay(client, upstream)
            else:
                upstream = self._forward(client, method, target, headers, rest)
        except _Refused as exc:
            if exc.status:
                body = f"{PROXY_MARKER} {exc.reason}\n".encode("utf-8", "replace")
                try:
                    client.sendall(f"HTTP/1.1 {exc.status} {_REASONS.get(exc.status, 'Error')}\r\n"
                                   f"Content-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                                   "Connection: close\r\n\r\n".encode("ascii") + body)
                except OSError:
                    pass
        except (OSError, ValueError):  # ValueError: select() on a socket stop() already closed
            pass
        finally:
            if upstream is not None:
                self._untrack(upstream)
            self._untrack(client)
            with self._lock:
                self._active -= 1

    def _connect_target(self, target: str) -> Tuple[str, int]:
        if "@" in target or "/" in target or not re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[^\s:\[\]]+):[0-9]{1,5}", target):
            self._refuse(target[:200], "malformed CONNECT target")
            raise _Refused(400, "malformed CONNECT target")
        try:
            _scheme, host, port = validate_url(f"https://{target}/")
        except FetchError as exc:
            self._refuse(target[:200], str(exc))
            raise _Refused(400, str(exc)) from None
        return host, port

    def _dial(self, target: str, host: str, port: int, path: str = "") -> socket.socket:
        if self._stopped.is_set():
            raise _Refused(503, "proxy is shutting down")
        try:
            # Resolve once, refuse any non-public address, connect to exactly the checked IP.
            sock = self.guard.create_connection((host.strip("[]"), port), self.connect_timeout)
        except BlockedAddressError as exc:
            self._refuse(target, str(exc))
            with self._lock:
                self.blocked += 1
            self._outcome(host, port, path, 403, "proxy")
            raise _Refused(403, f"blocked: {exc}") from None
        except OSError as exc:
            self._outcome(host, port, path, 502, "proxy")
            raise _Refused(502, f"cannot connect to {host}:{port} ({type(exc).__name__})") from None
        self._track(sock)
        try:
            peer = sock.getpeername()[:2]
        except OSError:
            peer = None
        if peer is not None and peer[1] == self.port and peer[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            # Only reachable with FRESH_WEB_ALLOW_PRIVATE=1: never let the proxy talk to itself.
            self._untrack(sock)
            self._refuse(target, "the proxy itself")
            with self._lock:
                self.blocked += 1
            self._outcome(host, port, path, 403, "proxy")
            raise _Refused(403, "blocked: the proxy itself")
        with self._lock:
            self.allowed.append(target)
        sock.settimeout(self.idle_timeout)
        return sock

    def _forward(self, client: socket.socket, method: str, target: str, headers: List[Tuple[str, str]],
                 rest: bytes) -> socket.socket:
        if not target.lower().startswith("http://"):
            # https and wss arrive as CONNECT; anything else (ftp:, origin-form paths) is not proxied.
            self._refuse(target[:200], "only CONNECT and absolute http:// requests are proxied")
            raise _Refused(400, "only CONNECT and absolute http:// requests are proxied")
        try:
            _scheme, host, port = validate_url(target)
        except FetchError as exc:
            self._refuse(target[:200], str(exc))
            raise _Refused(400, str(exc)) from None
        self._note_request(host, port)
        names = {n.lower() for n, _ in headers}
        lengths = [v for n, v in headers if n.lower() == "content-length"]
        if "transfer-encoding" in names:
            if lengths:
                raise _Refused(400, "both Transfer-Encoding and Content-Length")
            raise _Refused(501, "chunked request bodies are not supported")
        if len(lengths) > 1:
            raise _Refused(400, "more than one Content-Length")
        length = 0
        if lengths:
            if not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
                raise _Refused(400, "bad Content-Length")
            length = int(lengths[0])
        listed = set()
        for name, value in headers:
            if name.lower() == "connection":
                listed.update(t.strip().lower() for t in value.split(","))
        parts = urlsplit(target)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        self._sent(host, port, path)
        out = [f"{method} {path} HTTP/1.1"]
        for name, value in headers:
            low = name.lower()
            if low in _HOP_BY_HOP or low in listed:
                continue
            out.append(f"{name}: {value}")
        if "host" not in names:
            out.append(f"Host: {parts.netloc}")
        out.append("Connection: close")
        upstream = self._dial(f"[{host}]:{port}" if ":" in host else f"{host}:{port}", host, port, path)
        try:
            self._exchange(client, upstream, ("\r\n".join(out) + "\r\n\r\n").encode("latin-1"), rest, length,
                           (host, port, path))
        except BaseException:
            self._untrack(upstream)
            raise
        return upstream

    def _exchange(self, client: socket.socket, upstream: socket.socket, head: bytes, rest: bytes,
                  length: int, meta: Tuple[str, int, str] = ("", 0, "")) -> None:
        """Send one rewritten request (head and Content-Length body) and stream its response back."""
        if not self._send(upstream, head):
            return
        body = rest[:length]
        if body and not self._send(upstream, body):
            return
        left = length - len(body)
        while left > 0:
            chunk = client.recv(min(_CHUNK, left))
            if not chunk:
                return
            left -= len(chunk)
            if not self._send(upstream, chunk):
                return
        # Response: rewrite the head to close the client connection after it, then stream the rest.
        try:
            head_deadline = time.monotonic() + self.idle_timeout
            resp_head, resp_rest = _read_head(upstream, head_deadline)
            lines = resp_head.decode("latin-1").split("\r\n")
            status = _STATUS.match(lines[0])
            # 1xx interim heads (100 Continue, 103 Early Hints) come before the real answer: pass them on and record
            # the FINAL status (a 103 followed by a 302 or 404 must not look like a 103). 101 too: Upgrade is stripped
            # from every forwarded request (WebSockets use CONNECT), so a 101 here is never a real upgrade, and a
            # browser keeps reading after it.
            interim = 0
            while status and 100 <= int(status.group(1)) < 200:
                interim += 1
                if interim > 8:
                    raise _TooManyInterim()
                # hygiene: an interim head goes on without Connection / Upgrade (never a real upgrade here)
                shown = [lines[0]] + [ln for ln in lines[1:] if ln.partition(":")[0].strip().lower() not in _HOP_BY_HOP]
                if not self._send(client, ("\r\n".join(shown) + "\r\n\r\n").encode("latin-1")):
                    return
                buf = resp_rest
                while b"\r\n\r\n" not in buf:
                    if len(buf) > _HEAD_LIMIT or time.monotonic() > head_deadline:
                        raise _Refused(0, "no final response head")
                    left = head_deadline - time.monotonic()
                    if left <= 0:
                        raise _Refused(0, "no final response head")
                    original = upstream.gettimeout()
                    upstream.settimeout(left)
                    try:
                        chunk = upstream.recv(_CHUNK)
                    except socket.timeout:
                        raise _Refused(0, "no final response head") from None
                    finally:
                        upstream.settimeout(original)
                    if not chunk:
                        raise _Refused(0, "no final response head")
                    buf += chunk
                head_bytes, _, resp_rest = buf.partition(b"\r\n\r\n")
                lines = head_bytes.decode("latin-1").split("\r\n")
                status = _STATUS.match(lines[0])
        except _TooManyInterim:
            # deterministic: the host will do it again (the origin tells render.py not to retry)
            self._outcome(*meta, 502, "interim-flood")
            raise _Refused(502, "upstream sent no valid response head") from None
        except _Refused:
            self._outcome(*meta, 502, "proxy")
            raise _Refused(502, "upstream sent no valid response head") from None
        if status:
            self._outcome(*meta, int(status.group(1)), "upstream")
        kept = [lines[0]] + [ln for ln in lines[1:]
                             if ln.partition(":")[0].strip().lower() not in ("connection", "keep-alive",
                                                                              "proxy-connection")]
        kept.append("Connection: close")
        if not self._send(client, ("\r\n".join(kept) + "\r\n\r\n").encode("latin-1") + resp_rest):
            return
        idle_until = time.monotonic() + self.idle_timeout
        while not self._stopped.is_set() and time.monotonic() < idle_until:
            ready, _, _ = select.select([upstream], [], [], 0.5)
            if not ready:
                continue
            idle_until = time.monotonic() + self.idle_timeout
            chunk = upstream.recv(_CHUNK)
            if not chunk or not self._send(client, chunk):
                return

    def _send(self, sock: socket.socket, data: bytes) -> bool:
        if not self._spend(len(data)):
            log.info("proxy byte budget (%d) exhausted; closing", self.byte_budget)
            return False
        sock.sendall(data)
        return True

    def _relay(self, a: socket.socket, b: socket.socket) -> None:
        idle_until = time.monotonic() + self.idle_timeout
        while not self._stopped.is_set():
            try:
                ready, _, _ = select.select([a, b], [], [], 0.5)
            except (OSError, ValueError):
                return
            if not ready:
                if time.monotonic() > idle_until:
                    return
                continue
            idle_until = time.monotonic() + self.idle_timeout
            for src in ready:
                dst = b if src is a else a
                chunk = src.recv(_CHUNK)
                if not chunk or not self._send(dst, chunk):
                    return


_REASONS = {400: "Bad Request", 403: "Forbidden", 408: "Request Timeout", 431: "Request Header Fields Too Large",
            501: "Not Implemented", 502: "Bad Gateway", 503: "Service Unavailable"}


def _close(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
