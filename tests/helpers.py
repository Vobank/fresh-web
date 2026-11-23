"""Shared offline test helpers: fixtures, a fake fetcher and a local HTTP server."""

from __future__ import annotations

import gzip
import http.server
import socketserver
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

from fresh_web.config import Config
from fresh_web.fetcher import FetchError, Response

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_text(name: str) -> str:
    return fixture_bytes(name).decode("utf-8")


def test_config(**overrides) -> Config:
    # render="off": unit tests never start a real browser (render tests inject a fake one).
    base = dict(cache_enabled=False, cache_dir=None, host_interval=0.0, respect_robots=False, timeout=5.0, render="off")
    base.update(overrides)
    return Config(**base)


Route = Union[Tuple[int, Dict[str, str], bytes], Exception, Callable[..., Response]]


class FakeFetcher:
    """Maps URL prefixes to canned responses; records requests."""

    def __init__(self, routes: Optional[Dict[str, Route]] = None) -> None:
        self.routes: Dict[str, Route] = dict(routes or {})
        self.calls: List[Tuple[str, Dict]] = []

    def request(self, url: str, **kwargs) -> Response:
        self.calls.append((url, kwargs))
        for prefix in sorted(self.routes, key=len, reverse=True):
            if url.startswith(prefix):
                route = self.routes[prefix]
                if isinstance(route, Exception):
                    raise route
                if callable(route):
                    return route(url, **kwargs)
                status, headers, body = route
                return Response(url, url, status, {k.lower(): v for k, v in headers.items()}, body)
        raise FetchError("network", f"no fake route for {url}")

    get = request


class _Handler(http.server.BaseHTTPRequestHandler):
    routes: Dict[str, Callable[["_Handler"], None]] = {}

    def do_GET(self) -> None:  # noqa: N802
        handler = self.routes.get(self.path.split("?")[0])
        if handler is None:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"not found")
            return
        handler(self)

    do_POST = do_GET

    def log_message(self, *args) -> None:  # keep test output clean
        pass


class _QuietServer(socketserver.ThreadingTCPServer):
    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):
            return  # the client hung up on purpose (timeouts, size caps)
        super().handle_error(request, client_address)


class LocalServer:
    """A threaded HTTP server on 127.0.0.1 with programmable routes."""

    def __init__(self) -> None:
        handler = type("H", (_Handler,), {"routes": {}})
        self.routes = handler.routes
        self.httpd = _QuietServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> "LocalServer":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def add(self, path: str, status: int = 200, body: bytes = b"", headers: Optional[Dict[str, str]] = None,
            gzip_body: bool = False) -> None:
        def handle(h: _Handler) -> None:
            length = int(h.headers.get("Content-Length") or 0)
            if length:
                h.rfile.read(length)  # an unread request body makes Windows reset the connection
            payload = gzip.compress(body) if gzip_body else body
            h.send_response(status)
            for k, v in (headers or {}).items():
                h.send_header(k, v)
            if gzip_body:
                h.send_header("Content-Encoding", "gzip")
            h.send_header("Content-Length", str(len(payload)))
            h.end_headers()
            h.wfile.write(payload)

        self.routes[path] = handle

    def add_handler(self, path: str, fn: Callable[[_Handler], None]) -> None:
        self.routes[path] = fn


def temp_dir() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="fresh-web-test-")
