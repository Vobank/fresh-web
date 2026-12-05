"""JavaScript rendering fallback: the app-shell heuristic, the guard proxy's address policy, browser discovery,
the browser process lifecycle (with a fake browser script) and the Reader wiring. No real browser, no internet."""

import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
import subprocess
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

from fresh_web.cache import DiskCache
from fresh_web.config import Config
from fresh_web.guardproxy import GuardProxy
from fresh_web.netguard import NetGuard
from fresh_web.reader import Reader
from fresh_web import render as render_mod
from fresh_web.render import (RenderError, Rendered, Renderer, browser_args, browser_name, find_browser,
                              looks_js_rendered, navigation_problem, navigation_verdict, page_host_problem, proxy_policy_problem,
                              shell_fingerprint, shell_targets, sweep_stale_profiles, user_profile_root)
from fresh_web.render import _page_host_check, _same_site, is_fallback_root, sweep_fallback_roots
from fresh_web.runtime import Runtime

from .helpers import FIXTURES, FakeFetcher, LocalServer, temp_dir, test_config

FAKE_BROWSER = [sys.executable, str(FIXTURES / "fake_browser.py")]
ARTICLE = "<p>" + "A genuine paragraph of server-rendered article text that a reader can use. " * 12 + "</p>"


def shell(body: str, head: str = "") -> str:
    return f"<!doctype html><html><head><title>App</title>{head}</head><body>{body}</body></html>"


# ---------------------------------------------------------------------------- heuristic
class HeuristicTests(unittest.TestCase):
    def check(self, html, expected, text=None):
        from fresh_web.extract import extract_html

        if text is None:
            text = extract_html(html, "https://h.test/").markdown
        self.assertEqual(looks_js_rendered(html, text), expected, (html[:300], text[:200]))

    def test_app_shells_are_rendered(self):
        positives = [
            # create-react-app
            shell('<noscript>You need to enable JavaScript to run this app.</noscript><div id="root"></div>',
                  '<script defer src="/static/js/main.4f3a.js"></script>'),
            # Vue / Vite with a comment in the mount point
            shell('<div id="app"><!-- app --></div><script type="module" src="/assets/index-Bx1.js"></script>'),
            # Next.js client-only page
            shell('<div id="__next"></div><script src="/_next/static/chunks/main.js"></script>'),
            # Angular
            shell('<app-root></app-root><script src="runtime.js"></script><script src="main.js"></script>'),
            # a "Loading..." placeholder inside the mount point
            shell("<div id='root'>Loading...</div><script src='/bundle.js'></script>"),
            # an "enable JavaScript" notice with a short server-rendered header
            shell("<header>Acme Docs</header><noscript>Please enable JavaScript to view this site.</noscript>"
                  "<div id=container></div><script src='/js/site.js'></script>"),
            # nothing but a front-end bundle
            shell('<div class="wrapper"></div><script type="module" crossorigin src="/assets/app.js"></script>'),
            # a relative bundle name (TodoMVC style)
            shell('<section class="todoapp"></section><script defer src="app.bundle.js"></script>'),
        ]
        for html in positives:
            with self.subTest(html=html[:120]):
                self.check(html, True)

    def test_genuine_pages_are_not(self):
        negatives = [
            # short but genuine static page, no scripts at all
            shell("<h1>Example Domain</h1><p>This domain is for use in illustrative examples.</p>"),
            # short page with an analytics script only
            shell("<h1>Coming soon</h1><p>We launch in spring.</p>",
                  '<script async src="https://www.googletagmanager.com/gtag/js?id=G-1"></script>'),
            # a soft 404 page served with scripts
            shell("<h1>Page not found</h1><p>Sorry, we could not find that page.</p>"
                  "<script src='/js/menu.js'></script>"),
            # login wall: a password field means rendering would only show the same form
            shell("<form><input name=user><input type=password name=pw></form><div id='root'></div>"
                  "<script src='/static/js/main.js'></script>"),
            # a meta refresh: the browser would follow it to another page
            shell("<div id=root></div><script src='/app.js'></script>",
                  '<meta http-equiv="refresh" content="0; url=https://elsewhere.test/">'),
            # a full article with an empty widget mount point and a comments notice
            shell(f"<article><h1>Story</h1>{ARTICLE}</article><div id='app'></div>"
                  "<noscript>Please enable JavaScript to view the comments.</noscript>"
                  "<script src='/static/js/main.js'></script>"),
            # a server-rendered Next.js page (content is already there)
            shell(f'<div id="__next"><main>{ARTICLE}</main></div><script src="/_next/static/chunks/main.js"></script>'),
            # an empty mount point but no script at all: nothing would render it
            shell('<div id="root"></div>'),
        ]
        for html in negatives:
            with self.subTest(html=html[:120]):
                self.check(html, False)

    def test_bounded_work_on_long_text(self):
        html = shell('<div id="root"></div><script src="/static/js/main.js"></script>')
        self.assertFalse(looks_js_rendered(html, "word " * 5000))
        started = time.monotonic()
        looks_js_rendered("<div id=root" + " a=b" * 200000 + "><script>", "")
        self.assertLess(time.monotonic() - started, 2.0)


class ScanLinearTimeTests(unittest.TestCase):
    """Every markup scan of the render path is linear: Chrome dumps the text of <xmp>, <noscript>, <iframe>, ...
    unescaped, so the page controls raw openers in the DOM, and a scan holds the GIL (the whole server stalls).
    The regex versions took 62 s (_near_empty), 0.5-5 s (looks_js_rendered, shell_targets, shell_fingerprint) on
    inputs like these; the linear ones take a few hundredths. Bounds are generous for slow machines."""

    N = 400_000
    UNITS = ["<script ", "<style ", "<head ", "<template ", "<!--", "<div id=root ", "<div id=root>", "<div id=root> ",
             "<input ", "<input type ", "<meta ", "<meta http-equiv=", "<script src=", "<script src=src=",
             "<script src=/", "<script type=", "<link ", "<link href=", '<link href="', "<base href=", "a", "a=",
             'a="', "<app-root ", "<app-root>", "<", "< a", "<a ", "<1", "</script ", "id=root ", "url="]

    def inputs(self):
        for unit in self.UNITS:
            body = unit * (self.N // len(unit))
            yield unit, body
            yield unit + " (in xmp)", "<html><body><xmp>" + body + "</xmp></body></html>"
            yield unit + " (spaced)", (unit + " " * 50) * (self.N // (len(unit) + 50))
        yield "long tag", "<script><div id=root " + "a" * self.N + ">"
        yield "spaces after a mount", "<script><div id=root>" + " " * self.N + "x" * 70 + "</div>"

    def check(self, name, fn, bound=0.5):
        for label, markup in self.inputs():
            started = time.perf_counter()
            fn(markup)
            took = time.perf_counter() - started
            self.assertLess(took, bound, f"{name} on {label!r}: {took:.2f}s")

    def test_near_empty(self):
        self.check("_near_empty", render_mod._near_empty)

    def test_looks_js_rendered(self):
        self.check("looks_js_rendered", lambda markup: looks_js_rendered(markup, ""))

    def test_shell_fingerprint_and_targets(self):
        self.check("shell_fingerprint", shell_fingerprint)
        self.check("shell_targets", lambda markup: shell_targets(markup, "https://a.test/"))

    def test_dom_assets_and_navigation_verdict(self):
        self.check("dom_assets", render_mod.dom_assets)
        self.check("navigation_verdict", lambda markup: navigation_verdict(
            "https://a.test/", REQ, markup, ["/static/js/main.abc123.js"], incomplete=True))

    def test_long_attribute_runs_in_meta_tags(self):
        # `([a-zA-Z-]+)\s*=` retried inside a 2000-letter run was quadratic in every base / meta / link tag
        markup = ("<meta " + "a" * 1990 + ">") * 200
        started = time.perf_counter()
        self.assertEqual(shell_targets(markup, "https://a.test/"), [])
        self.assertLess(time.perf_counter() - started, 0.5)

    def test_near_empty_keeps_its_meaning(self):
        near_empty = render_mod._near_empty
        text = "<p>" + "Readable words of the page. " * 3 + "</p>"
        self.assertTrue(near_empty("<html><head><title>T</title><script>var a = '" + "x" * 500 + "';</script></head>"
                                   "<body><style>p{color:red}</style><template><p>" + "y" * 100 + "</p></template>"
                                   "<!-- " + "z" * 100 + " --><div id=root></div></body></html>"))
        self.assertFalse(near_empty("<html><body>" + text + "</body></html>"))
        # several elements of one kind: each end tag closes its own element, the text between them counts
        self.assertFalse(near_empty("<script>a</script>" + text + "<script>b</script><SCRIPT >c</script >"))
        self.assertTrue(near_empty("<script>a</script><script>" + "b" * 100 + "</script><script>c</script>"))
        # an opener without an end tag (raw text a page put in an <xmp>) stays text; later elements still go
        self.assertFalse(near_empty("<xmp>" + "<script " * 1000 + "</xmp>" + text))
        self.assertTrue(near_empty("<xmp><script </xmp><style>" + "s" * 100 + "</style>"))
        self.assertFalse(near_empty("<!-- never closed " + text))
        # a head holding scripts goes as a whole; a "<" with no ">" after it is text
        self.assertTrue(near_empty("<head><script>x</script><title>" + "t" * 100 + "</title></head><body></body>"))
        self.assertFalse(near_empty("<p>a</p> 1 < 2 and " + "more words " * 3))

    def test_heuristic_tag_scan_keeps_its_meaning(self):
        # a mount point with whitespace, comments and a short placeholder text before its end tag
        self.assertTrue(render_mod._empty_mount('<div class="x" id="root">\n  <!-- app -->  <!---->Loading</div >'))
        self.assertTrue(render_mod._empty_mount("<MAIN ID=app></main>"))
        self.assertTrue(render_mod._empty_mount("<app-root ng-version=1></app-root>"))
        self.assertFalse(render_mod._empty_mount("<div id=root>" + "x" * 61 + "</div>"))
        self.assertFalse(render_mod._empty_mount("<div id=root><p>content</p></div>"))
        self.assertFalse(render_mod._empty_mount("<div id=rooted></div>"))
        self.assertFalse(render_mod._empty_mount("<div id=root></main>"))
        self.assertFalse(render_mod._empty_mount("<div " + "a" * 301 + " id=root></div>"))
        self.assertFalse(render_mod._empty_mount("<div id=root"))
        self.assertTrue(render_mod._bundle('<script defer src="/static/js/main.4f3a.js"></script>'))
        self.assertTrue(render_mod._bundle("<script src='https://cdn.test/x/y/vendors-chunk.1a.js'>"))
        self.assertTrue(render_mod._bundle("<script src=x src=/_nuxt/a.js>"))
        self.assertTrue(render_mod._bundle('<script crossorigin type="module">'))
        self.assertFalse(render_mod._bundle('<script src="/js/menu.js"></script><p>main.js</p>'))
        self.assertFalse(render_mod._bundle('<script src="/' + "d/" * 200 + '_next/a.js">'))
        self.assertTrue(render_mod._has_attr("<form><INPUT name=u><input\ntype='password'>",
                                             render_mod._INPUT_OPEN, render_mod._PASSWORD_TYPE))
        self.assertFalse(render_mod._has_attr("<input name=u> type=password", render_mod._INPUT_OPEN,
                                              render_mod._PASSWORD_TYPE))

    def test_fingerprint_and_dom_assets_skip_the_same_regions(self):
        shell = ('<script>var a=1</script><noscript><link href="/css/noscript-fallback.css"></noscript>'
                 '<!-- <script src="/c.js"> --><script src="/real.js"></script>')
        self.assertEqual(shell_fingerprint(shell), ["/real.js"])
        self.assertEqual(render_mod.dom_assets(shell), {"/real.js"})
        only_inline = '<script>x()</script><noscript><link href="/css/noscript-fallback.css"></noscript>'
        self.assertEqual(shell_fingerprint(only_inline), [])

    def test_job_retries_without_memory_limit_before_taskkill(self):
        made = []

        class Job:
            def __init__(self, memory_limit=0):
                made.append(memory_limit)
                if memory_limit:
                    raise OSError("completion port refused")

            def assign(self, proc):
                pass

            def close(self):
                pass

        class Proc:
            pid = 1

        with mock.patch.object(render_mod.os, "name", "nt"), mock.patch.object(render_mod, "_WinJob", Job),                 mock.patch.object(render_mod.subprocess, "Popen", return_value=Proc()) as popen,                 mock.patch.object(render_mod, "_resume_process"):
            tree = render_mod._start_browser(["x"], ".", 1 << 30)
        self.assertEqual(made, [1 << 30, 0])
        self.assertIsNotNone(tree._job)
        self.assertEqual(popen.call_args[1]["creationflags"], 0x08000000 | 0x00000004)
        made.clear()

        class Never(Job):
            def __init__(self, memory_limit=0):
                made.append(memory_limit)
                raise OSError("no jobs")

        with mock.patch.object(render_mod.os, "name", "nt"), mock.patch.object(render_mod, "_WinJob", Never),                 mock.patch.object(render_mod.subprocess, "Popen", return_value=Proc()):
            tree = render_mod._start_browser(["x"], ".", 1 << 30)
        self.assertEqual(made, [1 << 30, 0])
        self.assertIsNone(tree._job)

    def test_dom_assets_reads_the_serialized_dom(self):
        dom = ('<html><head><link rel="stylesheet" href="/x&gt;y.css"><SCRIPT SRC="/UP.js"></SCRIPT>'
               '<script async="" src="/a.js?x=1&amp;y=2"></script><link data-x="1" href=" /d.css "></head>'
               "<body><script\nsrc='/nl.js'></script><script src=\"\"></script><img src=/img.png></body></html>")
        self.assertEqual(render_mod.dom_assets(dom), {"/x>y.css", "/UP.js", "/a.js?x=1&y=2", "/d.css", "/nl.js"})
        self.assertEqual(shell_fingerprint('<link href="/x>y.css"><script src="/a.js">'), ["/x>y.css", "/a.js"])
        # what a page wrote as raw text (the browser dumps it unescaped) or in a comment is not a tag
        raw = ('<xmp><script src="/x1.js"></xmp><noscript><link href="/x2.css"></noscript>'
               '<!-- <script src="/x3.js"> -->'
               '<script>document.write("<script src=/x4.js>")</script><title><link href=/x5.css></title><!---->'
               '<!--><script src="/ok1.js"></script><textarea><script src="/x6.js"></textarea >'
               '<iframe><link href="/x7.css"></iframe><link href="/ok2.css"><plaintext><script src="/x8.js">')
        self.assertEqual(render_mod.dom_assets(raw), {"/ok1.js", "/ok2.css"})
        self.assertEqual(render_mod.dom_assets('<p><script src="/a.js">var x;'), {"/a.js"})  # cut off: still read


# ---------------------------------------------------------------------------- proxy policy
PUBLIC = "93.184.216.34"
REQ = [("a.test", 443)]
REQ_APP = [("app.test", 443)]


class FakeGuard(NetGuard):
    """The real NetGuard policy on a fake resolver; every allowed dial lands on a local server instead."""

    TABLE = {
        "public.test": [PUBLIC],
        "app.test": [PUBLIC],
        "spa.test": [PUBLIC],
        "rebind.test": ["127.0.0.1"],
        "mixed.test": [PUBLIC, "10.0.0.1"],
        "meta.test": ["169.254.169.254"],
        "v6meta.test": ["::ffff:169.254.169.254"],
        "2130706433": ["127.0.0.1"],  # what an OS resolver makes of a numeric host
    }

    def __init__(self, upstream, allow_private=False, refuse=False):
        super().__init__(allow_private, resolver=self._fake_getaddrinfo)
        self.upstream = upstream
        self.refuse = refuse  # every allowed dial fails like a closed port
        self.dialed = []
        self.lookups = []

    def _fake_getaddrinfo(self, host, port, family=0, type=0, proto=0, flags=0):
        self.lookups.append(host)
        addrs = self.TABLE.get(host)
        if addrs is None:
            try:
                addrs = [str(ipaddress.ip_address(host))]
            except ValueError:
                raise socket.gaierror(socket.EAI_NONAME, "unknown host") from None
        out = []
        for a in addrs:
            if ":" in a:
                out.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (a, port, 0, 0)))
            else:
                out.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)))
        return out

    def _connect(self, sock, sockaddr):
        self.dialed.append(tuple(sockaddr[:2]))
        if self.refuse:
            raise ConnectionRefusedError("refused (test)")
        sock.connect(self.upstream)  # never the network: the checked public address maps to a local server


class EchoServer:
    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.addr = self.sock.getsockname()
        self.accepted = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.accepted += 1
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    @staticmethod
    def _echo(conn):
        with conn:
            while True:
                try:
                    data = conn.recv(4096)
                except OSError:
                    return
                if not data:
                    return
                conn.sendall(data)

    def close(self):
        self.sock.close()


class RawServer:
    """Answers every request with the given raw bytes (interim 1xx heads and all)."""

    def __init__(self, reply: bytes):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.addr = self.sock.getsockname()
        self.reply = reply
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                try:
                    data = b""
                    while b"\r\n\r\n" not in data:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    conn.sendall(self.reply)
                except OSError:
                    pass

    def close(self):
        self.sock.close()


class StatusServer:
    """Answers every request with the given status (and a small body), like a page host that errors."""

    def __init__(self, status=503, body=b"Service Unavailable", extra=b""):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.addr = self.sock.getsockname()
        self.reply = (f"HTTP/1.1 {status} X\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n".encode()
                      + extra + b"\r\n" + body)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._answer, args=(conn,), daemon=True).start()

    def _answer(self, conn):
        with conn:
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    data += chunk
                conn.sendall(self.reply)
            except OSError:
                pass

    def close(self):
        self.sock.close()


class HangServer:
    """Accepts connections and never answers (a slow or overloaded page host, a stalled CDN)."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.addr = self.sock.getsockname()
        self.held = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.held.append(conn)

    def close(self):
        self.sock.close()
        for c in self.held:
            c.close()


def exchange(port, data, until=b"\r\n\r\n", timeout=5.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.sendall(data)
    buf = b""
    while until not in buf:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    return s, buf


def read_all(s):
    buf = b""
    while True:
        try:
            chunk = s.recv(4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    return buf


class _closing:
    def __init__(self, server):
        self.server = server

    def __enter__(self):
        return self.server

    def __exit__(self, *exc):
        self.server.close()


class ProxyPolicyTests(unittest.TestCase):
    def setUp(self):
        self.echo = EchoServer()
        self.guard = FakeGuard(self.echo.addr)
        self.proxy = GuardProxy(self.guard, idle_timeout=5).start()

    def tearDown(self):
        self.proxy.stop()
        self.echo.close()

    def connect(self, target):
        s, head = exchange(self.proxy.port, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
        return s, head.split(b"\r\n", 1)[0].decode()

    def test_binds_loopback_on_a_random_port(self):
        self.assertEqual(self.proxy._server.server_address[0], "127.0.0.1")
        self.assertNotEqual(self.proxy.port, 0)
        self.assertEqual(self.proxy.url, f"http://127.0.0.1:{self.proxy.port}")

    def test_connect_to_public_host_tunnels_to_the_checked_address(self):
        s, status = self.connect("public.test:443")
        with s:
            self.assertIn("200", status)
            s.sendall(b"ping through the tunnel")
            self.assertEqual(s.recv(100), b"ping through the tunnel")
        self.assertEqual(self.guard.dialed, [(PUBLIC, 443)])
        self.assertEqual(self.guard.lookups, ["public.test"])  # resolved once, dialed that address
        self.assertEqual(self.proxy.allowed, ["public.test:443"])

    def test_private_loopback_and_metadata_targets_are_refused(self):
        for target in ["127.0.0.1:443", "localhost:443", "foo.localhost:443", "[::1]:443", "169.254.169.254:80",
                       "10.0.0.5:443", "192.168.1.1:80", "rebind.test:443", "mixed.test:443", "meta.test:80",
                       "v6meta.test:80", "metadata.google.internal:80", "printer.local:631", "2130706433:80",
                       "[::ffff:127.0.0.1]:443", "0.0.0.0:80"]:
            with self.subTest(target=target):
                s, status = self.connect(target)
                s.close()
                self.assertIn("403", status)
        self.assertEqual(self.guard.dialed, [])
        self.assertEqual(self.echo.accepted, 0)
        self.assertEqual(len(self.proxy.refused), 16)
        self.assertEqual(self.proxy.blocked, 16)  # all of them for a non-public address
        self.assertEqual(len(self.proxy.requests), 16)

    def test_malformed_targets_are_not_counted_as_blocked_addresses(self):
        for target in ["public.test:99999", "user@public.test:443"]:
            self.connect(target)[0].close()
        self.assertEqual(len(self.proxy.refused), 2)
        self.assertEqual(self.proxy.blocked, 0)

    def test_requests_are_recorded_in_order(self):
        for target in ["public.test:443", "rebind.test:443"]:
            self.connect(target)[0].close()
        exchange(self.proxy.port, b"GET http://Public.Test:81/x HTTP/1.1\r\nHost: x\r\n\r\n")[0].close()
        self.assertEqual(self.proxy.requests, [("public.test", 443), ("rebind.test", 443), ("public.test", 81)])

    def test_outcomes_record_refusals_failures_and_upstream_statuses(self):
        self.connect("public.test:443")[0].close()
        self.connect("rebind.test:443")[0].close()
        refusing = FakeGuard(self.echo.addr, refuse=True)
        proxy = GuardProxy(refusing, idle_timeout=5).start()
        self.addCleanup(proxy.stop)
        exchange(proxy.port, b"CONNECT public.test:443 HTTP/1.1\r\nHost: x\r\n\r\n")[0].close()
        exchange(proxy.port, b"GET http://public.test/a?b=1 HTTP/1.1\r\nHost: x\r\n\r\n")[0].close()
        self.assertEqual(self.proxy.outcomes, [("public.test", 443, "", 200, "upstream"),
                                               ("rebind.test", 443, "", 403, "proxy")])
        self.assertEqual(proxy.outcomes, [("public.test", 443, "", 502, "proxy"),
                                          ("public.test", 80, "/a?b=1", 502, "proxy")])
        with _closing(StatusServer(404)) as srv:
            guard = FakeGuard(srv.addr)
            statused = GuardProxy(guard, idle_timeout=5).start()
            self.addCleanup(statused.stop)
            s, _head = exchange(statused.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
            read_all(s)
            s.close()
            self.assertEqual(statused.outcomes, [("public.test", 80, "/x", 404, "upstream")])

    def test_interim_1xx_heads_are_skipped_and_the_final_status_is_recorded(self):
        final = b"HTTP/1.1 %d X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        hints = b"HTTP/1.1 103 Early Hints\r\nLink: </a.js>; rel=preload\r\n\r\n"
        cont = b"HTTP/1.1 100 Continue\r\n\r\n"
        for name, reply, want in (("103 then 302", hints + final % 302, 302), ("103 then 404", hints + final % 404, 404),
                                  ("100 then 200", cont + final % 200, 200),
                                  ("103 103 200", hints + hints + final % 200, 200)):
            with self.subTest(name), _closing(RawServer(reply)) as srv:
                proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=5).start()
                self.addCleanup(proxy.stop)
                s, head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
                body = head + read_all(s)
                s.close()
                self.assertEqual(proxy.outcomes, [("public.test", 80, "/x", want, "upstream")])
                self.assertTrue(body.endswith(b"ok"), body)
                self.assertIn(b"103" if b"103" in reply else b"100", body)  # interim heads are still passed on
        # an endless run of interim heads is bounded and recorded as a proxy failure
        with _closing(RawServer(hints * 12 + final % 200)) as srv:
            proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=5).start()
            self.addCleanup(proxy.stop)
            s, _head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
            read_all(s)
            s.close()
            self.assertEqual(proxy.outcomes, [("public.test", 80, "/x", 502, "interim-flood")])

    def test_101_on_the_forward_path_is_interim_and_the_final_status_is_recorded(self):
        # Upgrade is stripped from forwarded requests, so a 101 is never a real upgrade (WebSockets use CONNECT)
        final = b"HTTP/1.1 %d X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        sw = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
        for name, reply, want in (("101 then 302", sw + final % 302, 302), ("101 then 404", sw + final % 404, 404),
                                  ("101 then 200", sw + final % 200, 200)):
            with self.subTest(name), _closing(RawServer(reply)) as srv:
                proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=5).start()
                self.addCleanup(proxy.stop)
                s, head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
                body = head + read_all(s)
                s.close()
                self.assertEqual(proxy.outcomes, [("public.test", 80, "/x", want, "upstream")])
                self.assertTrue(body.endswith(b"ok"), body)

    def test_a_four_digit_status_is_not_read_as_an_interim_one(self):
        reply = b"HTTP/1.1 1000 X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        with _closing(RawServer(reply)) as srv:
            proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=5).start()
            self.addCleanup(proxy.stop)
            s, _head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
            read_all(s)
            s.close()
            self.assertEqual(proxy.outcomes, [])

    def test_an_endless_run_of_interim_heads_and_hsts_preloaded_hosts_are_deterministic(self):
        flood = [("public.test", 80, "/x", 502, "interim-flood")]
        self.assertIs(_page_host_check("http://public.test/x", flood)[1], False)
        self.assertIs(_page_host_check("http://public.test/x", [("public.test", 80, "/x", 502, "proxy")])[1], True)
        for host in ("site.app", "x.web.app", "x.pages.dev", "a.workers.dev", "a.fly.dev", "a.foo", "a.new", "a.bank",
                     "a.insurance", "a.day", "a.esq", "a.mov", "a.zip", "a.nexus", "a.phd", "a.prof", "a.boo",
                     "a.rsvp"):
            problem, transient = _page_host_check(f"http://{host}/", [])
            self.assertIn("HSTS", problem)
            self.assertIs(transient, False)
        self.assertIsNone(_page_host_check("http://site.test/", [])[1])

    def test_the_head_deadline_bounds_a_slowly_dripping_head(self):
        from fresh_web.guardproxy import _Refused, _read_head

        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.settimeout(30)
        stop = threading.Event()

        def drip():
            while not stop.is_set():
                try:
                    b.sendall(b"x")  # never a blank line
                except OSError:
                    return
                stop.wait(0.1)

        threading.Thread(target=drip, daemon=True).start()
        self.addCleanup(stop.set)
        start = time.monotonic()
        with self.assertRaises(_Refused) as ctx:
            _read_head(a, time.monotonic() + 0.5)
        self.assertEqual(ctx.exception.status, 408)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(a.gettimeout(), 30)

    def test_the_forward_path_interim_loop_has_a_per_read_deadline(self):
        class Dripper(RawServer):
            def _serve(self):
                while True:
                    try:
                        conn, _ = self.sock.accept()
                    except OSError:
                        return
                    with conn:
                        try:
                            conn.recv(4096)
                            conn.sendall(b"HTTP/1.1 103 Early Hints\r\n\r\n")
                            for _ in range(100):  # the final head never completes
                                conn.sendall(b"X")
                                time.sleep(0.1)
                        except OSError:
                            pass

        with _closing(Dripper(b"")) as srv:
            proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=1).start()
            self.addCleanup(proxy.stop)
            start = time.monotonic()
            s, _head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
            read_all(s)
            s.close()
            self.assertLess(time.monotonic() - start, 5)
            self.assertEqual(proxy.outcomes, [("public.test", 80, "/x", 502, "proxy")])

    def test_nine_interim_101s_are_a_flood_and_forwarded_interim_heads_lose_upgrade(self):
        sw = b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
        final = b"HTTP/1.1 200 X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
        with _closing(RawServer(sw * 9 + final)) as srv:
            proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=5).start()
            self.addCleanup(proxy.stop)
            s, _head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
            read_all(s)
            s.close()
            self.assertEqual(proxy.outcomes, [("public.test", 80, "/x", 502, "interim-flood")])
        with _closing(RawServer(sw + final)) as srv:
            proxy = GuardProxy(FakeGuard(srv.addr), idle_timeout=5).start()
            self.addCleanup(proxy.stop)
            s, head = exchange(proxy.port, b"GET http://public.test/x HTTP/1.1\r\nHost: x\r\n\r\n")
            body = head + read_all(s)
            s.close()
            self.assertIn(b"101", body)
            self.assertNotIn(b"websocket", body.lower())
            self.assertEqual(body.lower().count(b"connection:"), 1)  # only the final head's Connection: close

    def test_a_connect_is_not_the_plain_http_document_request(self):
        for url, host, port in (("http://x.test/", "x.test", 80), ("http://x.test:8080/", "x.test", 8080),
                                ("http://x.dev:8080/", "x.dev", 8080), ("http://x.test/a", "x.test", 80),
                                ("http://x.test:8080/a?b=1", "x.test", 8080)):
            with self.subTest(url):
                problem, transient = _page_host_check(url, [(host, port, "", 200, "upstream")], [(host, port, "")])
                self.assertIn("HSTS", problem)
                self.assertIs(transient, False)
        # a real plain-http request alongside the tunnel is still judged on its own
        host = "x.test"
        self.assertEqual(_page_host_check("http://x.test:8080/", [(host, 8080, "", 200, "upstream"),
                                                                  (host, 8080, "/", 200, "upstream")],
                                          [(host, 8080, ""), (host, 8080, "/")]), ("", None))
        self.assertIn("redirected", _page_host_check("http://x.test:8080/", [(host, 8080, "", 200, "upstream"),
                                                                             (host, 8080, "/", 302, "upstream")])[0])
        # https pages are unaffected
        self.assertEqual(_page_host_check("https://x.test/", [(host, 443, "", 200, "upstream")]), ("", None))

    def test_the_proxys_error_page_starts_with_the_marker(self):
        from fresh_web.guardproxy import PROXY_MARKER

        s, head = exchange(self.proxy.port, b"CONNECT rebind.test:443 HTTP/1.1\r\nHost: x\r\n\r\n")
        body = head + read_all(s)
        s.close()
        self.assertIn(b"403", body.split(b"\r\n", 1)[0])
        self.assertIn(PROXY_MARKER.encode() + b" blocked", body)

    def test_malformed_connect_targets(self):
        for target in ["public.test", "public.test:443/x", "user@public.test:443", "public.test:99999",
                       "a:b:443", "pub\u00adlic.test:443", ":443"]:
            with self.subTest(target=target):
                s, status = self.connect(target)
                s.close()
                self.assertIn("400", status)
        self.assertEqual(self.guard.dialed, [])

    def test_plain_http_is_forwarded_in_origin_form_with_connection_close(self):
        with LocalServer() as srv:
            seen = {}

            def handler(h):
                seen["line"] = h.requestline
                seen["headers"] = dict(h.headers)
                n = int(h.headers.get("Content-Length") or 0)
                seen["body"] = h.rfile.read(n) if n else b""
                h.send_response(200)
                h.send_header("Content-Type", "text/plain")
                h.send_header("Connection", "keep-alive")
                h.send_header("Content-Length", "5")
                h.end_headers()
                h.wfile.write(b"hello")

            srv.add_handler("/path", handler)
            self.guard.upstream = ("127.0.0.1", srv.port)
            req = (b"POST http://public.test:8080/path?q=1 HTTP/1.1\r\nHost: public.test:8080\r\n"
                   b"Proxy-Connection: keep-alive\r\nConnection: keep-alive, X-Drop\r\nX-Drop: 1\r\nX-Keep: 2\r\n"
                   b"Proxy-Authorization: Basic Zm9vOmJhcg==\r\nContent-Length: 4\r\n\r\nbody")
            s, head = exchange(self.proxy.port, req)
            with s:
                resp = head + read_all(s)
        self.assertEqual(seen["line"], "POST /path?q=1 HTTP/1.1")
        lowered = {k.lower(): v for k, v in seen["headers"].items()}
        self.assertEqual(lowered["connection"], "close")
        self.assertEqual(lowered["x-keep"], "2")
        for hop in ("proxy-connection", "x-drop", "proxy-authorization"):
            self.assertNotIn(hop, lowered)
        self.assertEqual(seen["body"], b"body")
        self.assertTrue(resp.startswith(b"HTTP/1.0 200") or resp.startswith(b"HTTP/1.1 200"), resp[:40])
        self.assertIn(b"Connection: close", resp)
        self.assertNotIn(b"keep-alive", resp)
        self.assertTrue(resp.endswith(b"hello"))
        self.assertEqual(self.guard.dialed, [(PUBLIC, 8080)])

    def test_plain_http_to_private_addresses_is_refused(self):
        with LocalServer() as srv:
            hits = []
            srv.add_handler("/", lambda h: hits.append(h.path))
            for url in [f"http://127.0.0.1:{srv.port}/", f"http://localhost:{srv.port}/",
                        "http://169.254.169.254/latest/meta-data/", "http://rebind.test/"]:
                with self.subTest(url=url):
                    s, head = exchange(self.proxy.port, f"GET {url} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
                    s.close()
                    self.assertIn(b" 403 ", head.split(b"\r\n", 1)[0])
            self.assertEqual(hits, [])
        self.assertEqual(self.guard.dialed, [])

    def test_only_connect_and_absolute_http_are_proxied(self):
        for line in ["GET ftp://public.test/x HTTP/1.1", "GET /relative HTTP/1.1", "GET https://public.test/ HTTP/1.1",
                     "GET http://user:pw@public.test/ HTTP/1.1", "BROKEN", "G\x00T http://public.test/ HTTP/1.1"]:
            with self.subTest(line=line):
                s, head = exchange(self.proxy.port, (line + "\r\nHost: public.test\r\n\r\n").encode("latin-1"))
                s.close()
                self.assertIn(b" 400 ", head.split(b"\r\n", 1)[0])
        s, head = exchange(self.proxy.port, b"POST http://public.test/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n")
        s.close()
        self.assertIn(b" 501 ", head)
        self.assertEqual(self.guard.dialed, [])

    def post(self, *header_lines, raw=None):
        head = b"POST http://public.test/ HTTP/1.1\r\nHost: public.test\r\n"
        head += raw if raw is not None else "".join(h + "\r\n" for h in header_lines).encode("latin-1")
        s, resp = exchange(self.proxy.port, head + b"\r\n")
        s.close()
        return resp.split(b"\r\n", 1)[0]

    def test_header_values_with_bare_cr_or_lf_are_refused(self):
        for raw in (b"X-A: one\ntwo: 3\r\n", b"X-A: one\rtwo\r\n", b"X-A\n: v\r\n"):
            with self.subTest(raw=raw):
                self.assertIn(b" 400 ", self.post(raw=raw))
        s, head = exchange(self.proxy.port, b"GET http://public.test/a\nb HTTP/1.1\r\nHost: x\r\n\r\n")
        s.close()
        self.assertIn(b" 400 ", head)
        self.assertEqual(self.guard.dialed, [])

    def test_ambiguous_request_framing_is_refused(self):
        cases = [("Content-Length: 4", "Content-Length: 5"), ("Content-Length: 4", "Content-Length: 4"),
                 ("Content-Length: 4, 4",), ("Content-Length: -1",), ("Content-Length: \xb2",),
                 ("Content-Length: 4", "Transfer-Encoding: chunked"), ("Transfer-Encoding: chunked",
                                                                          "Content-Length: 4")]
        for lines in cases:
            with self.subTest(lines=lines):
                self.assertIn(b" 400 ", self.post(*lines))
        self.assertIn(b" 501 ", self.post("Transfer-Encoding: chunked"))  # alone: unsupported, as before
        self.assertEqual(self.guard.dialed, [])

    def test_stop_closes_open_tunnels(self):
        s, status = self.connect("public.test:443")
        self.assertIn("200", status)
        s.settimeout(5)
        started = time.monotonic()
        self.proxy.stop()
        try:
            self.assertEqual(s.recv(10), b"")
        except OSError:
            pass  # a reset is just as closed
        s.close()
        self.assertLess(time.monotonic() - started, 5)

    def test_byte_budget_closes_the_tunnel(self):
        self.proxy.stop()
        self.proxy = GuardProxy(self.guard, idle_timeout=5, byte_budget=1000).start()
        s, status = self.connect("public.test:443")
        self.assertIn("200", status)
        s.settimeout(5)
        got = b""
        try:
            for _ in range(10):
                s.sendall(b"y" * 400)
                got += s.recv(4096)
        except OSError:
            pass
        s.close()
        self.assertLessEqual(len(got), 1000)
        self.assertGreaterEqual(self.proxy.bytes_relayed, 1000)

    def test_proxy_never_connects_to_itself(self):
        self.proxy.stop()
        guard = NetGuard(allow_private=True)  # FRESH_WEB_ALLOW_PRIVATE=1: loopback is allowed, the proxy is not
        self.proxy = GuardProxy(guard, idle_timeout=5).start()
        s, status = self.connect(f"127.0.0.1:{self.proxy.port}")
        s.close()
        self.assertIn("403", status)
        self.assertIn("the proxy itself", self.proxy.refused[0][1])


# ---------------------------------------------------------------------------- discovery
class DiscoveryTests(unittest.TestCase):
    def test_env_var_wins(self):
        found = find_browser({"FRESH_WEB_BROWSER": "/opt/my/chrome"}, "linux", isfile=lambda p: p == "/opt/my/chrome",
                             which=lambda n: "/usr/bin/" + n)
        self.assertEqual(found.path, "/opt/my/chrome")

    def test_env_var_problems_are_reported_not_ignored(self):
        found = find_browser({"FRESH_WEB_BROWSER": "/missing/chrome"}, "linux", isfile=lambda p: False,
                             which=lambda n: "/usr/bin/" + n)
        self.assertIsNone(found.path)
        self.assertIn("does not point to a file", found.problem)
        # a batch file would run through cmd.exe, which re-parses the URL argument
        found = find_browser({"FRESH_WEB_BROWSER": r"C:\tools\chrome.cmd"}, "win32", isfile=lambda p: True,
                             which=lambda n: None)
        self.assertIsNone(found.path)
        self.assertIn(".exe", found.problem)

    def test_windows_standard_paths(self):
        env = {"PROGRAMFILES": r"C:\Program Files", "PROGRAMFILES(X86)": r"C:\Program Files (x86)",
               "LOCALAPPDATA": r"C:\Users\u\AppData\Local"}
        edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        self.assertEqual(find_browser(env, "win32", isfile=lambda p: p == edge, which=lambda n: None).path, edge)
        chrome = r"C:\Users\u\AppData\Local\Google\Chrome\Application\chrome.exe"
        both = {edge, chrome}
        self.assertEqual(find_browser(env, "win32", isfile=both.__contains__, which=lambda n: None).path, chrome)

    def test_macos_and_linux_paths(self):
        mac = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
        self.assertEqual(find_browser({"HOME": "/Users/u"}, "darwin", isfile=lambda p: p == mac,
                                      which=lambda n: None).path, mac)
        linux = "/usr/bin/chromium-browser"
        self.assertEqual(find_browser({}, "linux", isfile=lambda p: p == linux, which=lambda n: None).path, linux)

    def test_path_fallback_and_nothing_found(self):
        self.assertEqual(find_browser({}, "linux", isfile=lambda p: False,
                                      which=lambda n: "/snap/bin/chromium" if n == "chromium" else None).path,
                         "/snap/bin/chromium")
        # on Windows only an .exe found on PATH counts
        self.assertIsNone(find_browser({}, "win32", isfile=lambda p: False,
                                       which=lambda n: r"C:\bin\chrome.cmd").path)
        found = find_browser({}, "linux", isfile=lambda p: False, which=lambda n: None)
        self.assertIsNone(found.path)
        self.assertIn("no Chrome", found.problem)

    def test_names(self):
        self.assertEqual(browser_name(r"C:\x\msedge.exe"), "Edge")
        self.assertEqual(browser_name("/usr/bin/google-chrome"), "Chrome")
        self.assertEqual(browser_name("/usr/bin/chromium-browser"), "Chromium")

    def test_config(self):
        self.assertEqual(Config.from_env({}).render, "auto")
        for off in ("off", "0", "false", "no", " OFF "):
            self.assertEqual(Config.from_env({"FRESH_WEB_RENDER": off}).render, "off")
        self.assertEqual(Config.from_env({"FRESH_WEB_RENDER": "whatever"}).render, "auto")
        self.assertEqual(Config.from_env({"FRESH_WEB_BROWSER": ' "/x/chrome" '}).browser, "/x/chrome")
        mem = {"": 2048, "0": 0, "100": 256, "4096": 4096, "junk": 2048, "-5": 0}
        for raw, mb in mem.items():
            self.assertEqual(Config.from_env({"FRESH_WEB_RENDER_MAX_MEM_MB": raw}).render_max_mem_mb, mb, raw)
        self.assertEqual(Renderer.from_config(test_config(render_max_mem_mb=777)).max_memory_mb, 777)
        self.assertIsNone(Runtime(test_config()).renderer)
        rt = Runtime(test_config(render="auto", browser="/nonexistent/chrome"))
        self.assertIsNotNone(rt.renderer)
        self.assertIs(rt.reader.renderer, rt.renderer)
        self.assertFalse(rt.renderer.available())


# ---------------------------------------------------------------------------- browser process
def _alive(pid):
    if os.name == "nt":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        if not handle:
            return False
        try:
            return k32.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # WAIT_TIMEOUT: still running
        finally:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie is dead for our purposes
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


class RendererProcessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_dir()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def renderer(self, **kw):
        kw.setdefault("command", FAKE_BROWSER)
        if "guard_factory" not in kw:  # like Chrome, the fake loads the page through the proxy: it needs a host to dial
            echo = EchoServer()
            self.addCleanup(echo.close)
            kw["guard_factory"] = lambda: FakeGuard(echo.addr)
        return Renderer(tmp_root=self.root, **kw)

    def assert_no_profiles_left(self):
        self.assertEqual(os.listdir(user_profile_root(self.root)), [])

    def test_dump_returns_dom_and_launches_with_the_safe_switches(self):
        res = self.renderer().render("https://app.test/?mode=dump", 20)
        self.assertIn("This text exists only after JavaScript ran", res.html)
        switches = json.loads(re.search(r"<!--ARGS:(.*?)-->", res.html).group(1))
        proxy = next(s for s in switches if s.startswith("--proxy-server="))
        self.assertRegex(proxy, r"^--proxy-server=http://127\.0\.0\.1:\d+$")
        for required in ("--headless=new", "--proxy-bypass-list=<-loopback>", "--disable-quic",
                         "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-extensions",
                         "--no-first-run", "--disable-background-networking", "--disable-sync", "--dump-dom"):
            self.assertIn(required, switches)
        self.assertTrue(any(s.startswith("--virtual-time-budget=") for s in switches))
        profile = next(s.split("=", 1)[1] for s in switches if s.startswith("--user-data-dir="))
        self.assertEqual(os.path.dirname(profile), user_profile_root(self.root))
        for forbidden in ("--no-sandbox", "--disable-web-security", "--remote-debugging", "--single-process",
                          "--allow-running-insecure-content", "--ignore-certificate-errors"):
            self.assertFalse(any(s.startswith(forbidden) for s in switches), forbidden)
        self.assertFalse(res.truncated)
        self.assert_no_profiles_left()

    def test_switch_list_never_disables_the_sandbox(self):
        args = browser_args("http://127.0.0.1:1", "/tmp/p", 5000, "de-DE", 9000)
        self.assertNotIn("--no-sandbox", args)
        self.assertIn("--lang=de-DE", args)
        self.assertIn("--timeout=9000", args)
        self.assertEqual(args[-1], "--dump-dom")

    def guarded(self, **kw):
        echo = EchoServer()
        self.addCleanup(echo.close)
        return self.renderer(guard_factory=lambda: FakeGuard(echo.addr), **kw)

    def test_browser_traffic_goes_through_the_guard_proxy(self):
        res = self.guarded().render("https://public.test/?mode=proxy&target=127.0.0.1:9", 20)
        self.assertIn("CONNECT status: HTTP/1.1 403", res.html)
        self.assertIn("GET status: HTTP/1.1 403", res.html)
        self.assertEqual(res.refused, 2)
        self.assertEqual(res.blocked, 2)
        self.assertEqual(res.refused_targets, ["127.0.0.1:9", "127.0.0.1:9"])
        self.assert_no_profiles_left()

    def test_allow_private_never_opens_the_proxy_to_private_addresses(self):
        # FRESH_WEB_ALLOW_PRIVATE=1 is for the fetcher; the browser's proxy stays public-only.
        self.assertFalse(Renderer(allow_private=True, command=FAKE_BROWSER)._guard_factory().allow_private)
        res = self.guarded(allow_private=True).render("https://public.test/?mode=proxy&target=127.0.0.1:9", 20)
        self.assertIn("CONNECT status: HTTP/1.1 403", res.html)
        self.assertIn("GET status: HTTP/1.1 403", res.html)
        self.assertEqual(res.blocked, 2)

    def test_a_page_on_a_private_address_is_not_rendered(self):
        pidfile = os.path.join(self.root, "started.txt")
        for host in ("127.0.0.1:8080", "localhost", "[::1]", "10.1.2.3", "rebind.test", "mixed.test", "meta.test"):
            with self.subTest(host=host):
                with self.assertRaises(RenderError) as ctx:
                    self.guarded(allow_private=True).render(f"http://{host}/?mode=dump&pidfile={quote(pidfile)}", 20)
                self.assertIn("private address", str(ctx.exception))
        self.assertFalse(os.path.exists(pidfile), "the browser was started for a private page")
        self.assert_no_profiles_left()

    def test_a_browser_that_goes_to_another_host_first_is_not_used(self):
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render("https://app.test/?mode=dump&lead=127.0.0.1:9", 20)
        self.assertIn("different host", str(ctx.exception))
        self.assert_no_profiles_left()
        # a browser that also contacts other hosts (its vendor's services, a CDN) is fine
        res = self.renderer().render("https://public.test/?mode=proxy&target=127.0.0.1:9", 20)
        self.assertIn("CONNECT status", res.html)

    def test_shell_fingerprint(self):
        self.assertEqual(shell_fingerprint(SPA.decode()), ["/static/js/main.js"])
        self.assertEqual(shell_fingerprint('<script src="a.js"></script><link href=b.css rel=stylesheet>'
                                           "<script src='data:x'></script><script>var x</script>"
                                           '<link rel="x" href="a.js&amp;v=1">'), ["a.js", "b.css", "a.js&v=1"])
        self.assertEqual(shell_fingerprint("<p>no tags</p>"), [])

    def test_a_dom_without_the_shells_own_tags_is_not_used(self):
        dom = "<html><body><script src='/static/js/main.js'></script>text</body></html>"
        self.assertEqual(navigation_problem("https://a.test/", REQ, dom, ["/static/js/main.js", "/x.css"]), "")
        self.assertIn("no longer contains", navigation_problem("https://a.test/", REQ, "<html>other</html>",
                                                               ["/static/js/main.js"]))
        self.assertEqual(navigation_problem("https://a.test/", REQ, "<html>other</html>", []), "")

    def test_fingerprints_are_compared_as_parsed_attribute_values(self):
        url = "https://a.test/app"
        shell_html = '<script src="/main.js?v=1&amp;h=2"></script><link rel=stylesheet href="/app.css?a=1&amp;b=2">'
        fp = shell_fingerprint(shell_html)
        self.assertEqual(fp, ["/main.js?v=1&h=2", "/app.css?a=1&b=2"])
        # Chrome re-serialises & as &amp; in an attribute; the parsed values are equal
        dom = '<html><body><script src="/main.js?v=1&amp;h=2"></script>text</body></html>'
        self.assertEqual(navigation_problem(url, REQ, dom, fp), "")
        # the same value in other quoting, or as an absolute URL
        for tag in ("<script src='/main.js?v=1&h=2'></script>", "<script src=/main.js?v=1&amp;h=2></script>",
                    '<script src="https://a.test/main.js?v=1&amp;h=2"></script>'):
            with self.subTest(tag=tag):
                self.assertEqual(navigation_problem(url, REQ, f"<html><body>{tag}</body></html>", fp), "")
        # a bare substring in text or a comment is not a tag
        self.assertIn("no longer contains", navigation_problem(url, REQ, "<html><body><p>/main.js?v=1&h=2 and "
                                                               "/app.css?a=1&b=2</p></body></html>", fp))
        self.assertIn("no longer contains", navigation_problem(url, REQ, "<html><!-- <script src='/main.js?v=1&h=2'>"
                                                               "--></html>", fp))

    def test_generic_fingerprints_are_ignored(self):
        url = "https://a.test/app"
        other = "<html><body>some other page</body></html>"
        for generic in (["/"], ["/favicon.ico"], ["a.js"], ["/", "/favicon.ico", "x.css"], ["/apple-touch-icon.png"],
                        ["/robots.txt?x=1"]):
            with self.subTest(fingerprint=generic):
                self.assertEqual(navigation_problem(url, REQ, other, generic), "")
        # one specific value still counts, next to generic ones
        self.assertIn("no longer contains", navigation_problem(url, REQ, other, ["/favicon.ico", "/static/app.3f2a.js"]))
        self.assertEqual(navigation_problem(url, REQ, '<script src="/static/app.3f2a.js"></script>',
                                            ["/favicon.ico", "/static/app.3f2a.js"]), "")

    def test_navigation_problem_detection(self):
        url = "https://www.example.com/app"
        ok = "<html><head><title>x</title></head><body>fine</body></html>"
        self.assertEqual(navigation_problem(url, [("www.example.com", 443)], ok), "")
        self.assertEqual(navigation_problem(url, [("www.example.com", 443), ("cdn.other.net", 443)], ok), "")
        self.assertEqual(navigation_problem("https://EXAMPLE.com./a", [("example.com", 443)], ok), "")
        self.assertIn("different host", navigation_problem(url, [("evil.test", 443)], ok))
        # the order says nothing: a real browser first talks to its vendor, and a CDN looks like a redirect
        self.assertEqual(navigation_problem(url, [("clients2.google.com", 80), ("www.example.com", 443)], ok), "")
        req = [("www.example.com", 443)]
        for tag in ('<base href="https://evil.test/">', "<link rel='canonical' href=https://evil.test/p>",
                    '<link rel="alternate canonical" href="//evil.test/p">',
                    '<meta http-equiv="refresh" content="0; url=https://evil.test/x">',
                    '<META HTTP-EQUIV=Refresh CONTENT="3;URL=\'http://evil.test/\'">',
                    '<base href="https://evil.test/">'.replace("https:", "https&#58;")):
            with self.subTest(tag=tag):
                self.assertIn("another site", navigation_problem(url, req, f"<html><head>{tag}</head></html>"))
        for tag in ('<base href="/sub/">', '<link rel="canonical" href="https://example.com/app">',
                    '<link rel="canonical" href="/app">', '<link rel="stylesheet" href="https://cdn.test/a.css">',
                    '<meta http-equiv="refresh" content="30">', '<base href="javascript:void(0)">'):
            with self.subTest(tag=tag):
                self.assertEqual(navigation_problem(url, req, f"<html><head>{tag}</head></html>"), "")

    def test_an_empty_proxy_log_means_the_browser_did_not_use_the_proxy(self):
        ok = "<html><head><title>x</title></head><body>fine</body></html>"
        problem = navigation_problem("https://a.test/", [], ok)
        self.assertIn("did not go through the guard proxy", problem)
        self.assertIn("policy", problem)
        # whatever else is fine
        self.assertEqual(navigation_problem("https://a.test/", [("a.test", 443)], ok), "")

    def test_same_site_is_approximate_but_covers_subdomains(self):
        # app.example-site.test with a canonical to the apex (verified live): not a navigation
        url = "http://app.example-site.test/p"
        req = [("app.example-site.test", 80)]
        done = [("app.example-site.test", 80, "/p", 200, "upstream")]
        for target in ("https://example-site.test/p", "https://www.example-site.test/p",
                       "https://deep.app.example-site.test/p", "http://app.example-site.test/other"):
            with self.subTest(target=target):
                self.assertEqual(navigation_problem(url, req, f"<link rel='canonical' href='{target}'>", outcomes=done), "")
        for target in ("https://example-site.test.evil.test/p", "https://evil-example-site.test/p",
                       "https://other.test/p"):
            with self.subTest(target=target):
                self.assertIn("another site", navigation_problem(url, req, f"<link rel='canonical' href='{target}'>", outcomes=done))

    def test_same_site_ip_literals_and_shared_hosting_suffixes(self):
        self.assertTrue(_same_site("1.2.3.4", "1.2.3.4"))
        self.assertFalse(_same_site("1.2.3.4", "2.3.4.5"))
        self.assertFalse(_same_site("11.2.3.4", "1.2.3.4"))
        self.assertFalse(_same_site("1.2.3.4", "3.4"))  # no suffix match for an IP literal
        self.assertFalse(_same_site("::1", "1"))
        for suffix in render_mod.SHARED_SUFFIXES:
            with self.subTest(suffix=suffix):
                self.assertFalse(_same_site("tenant." + suffix, suffix))
                self.assertFalse(_same_site(suffix, "tenant." + suffix))
                self.assertFalse(_same_site("a." + suffix, "b." + suffix))
                self.assertTrue(_same_site("a." + suffix, "a." + suffix))
                self.assertTrue(_same_site("x.a." + suffix, "a." + suffix))  # inside one tenant
        self.assertFalse(_same_site("bucket.s3.amazonaws.com", "amazonaws.com"))
        self.assertTrue(_same_site("app.example-site.test", "example-site.test"))
        url, req = "https://user.github.io/p", [("user.github.io", 443)]
        self.assertIn("another site", navigation_problem(url, req, "<link rel=canonical href='https://github.io/p'>"))
        self.assertEqual(navigation_problem(url, req, "<link rel=canonical href='https://user.github.io/q'>"), "")

    def test_targets_the_shell_already_had_are_ignored(self):
        url = "https://myapp.vercel.test/page"
        req = [("myapp.vercel.test", 443)]
        shell_html = ('<html><head><link rel="canonical" href="https://www.brand.test/page">'
                      '<base href="https://cdn.brand.test/assets/"></head><body><div id=root></div></body></html>')
        known = shell_targets(shell_html, url)
        self.assertEqual(known, ["https://www.brand.test/page", "https://cdn.brand.test/assets/"])
        dom = shell_html.replace("<div id=root></div>", "<p>rendered</p>")
        self.assertIn("another site", navigation_problem(url, req, dom))  # without the shell's list: a different site
        self.assertEqual(navigation_problem(url, req, dom, known_targets=known), "")
        # only what the shell had is ignored: a target that appears after rendering still counts
        injected = dom.replace("</head>", '<link rel="canonical" href="https://evil.test/"></head>')
        self.assertIn("another site", navigation_problem(url, req, injected, known_targets=known))
        # a relative canonical in the shell resolves the same way in both
        self.assertEqual(shell_targets('<link rel=canonical href="/a?x=1&amp;y=2">', "https://h.test/p"),
                         ["https://h.test/a?x=1&y=2"])

    def test_page_host_problem(self):
        https = "https://app.test/x"
        self.assertEqual(page_host_problem(https, []), "")
        self.assertEqual(page_host_problem(https, [("app.test", 443, "", 200, "upstream")]), "")
        self.assertIn("could not connect", page_host_problem(https, [("app.test", 443, "", 502, "proxy")]))
        self.assertIn("could not connect", page_host_problem(https, [("app.test", 443, "", 403, "proxy")]))
        # one tunnel that worked is enough; other hosts and ports do not count
        self.assertEqual(page_host_problem(https, [("app.test", 443, "", 502, "proxy"),
                                                   ("app.test", 443, "", 200, "upstream")]), "")
        self.assertEqual(page_host_problem(https, [("cdn.test", 443, "", 502, "proxy"),
                                                   ("app.test", 8443, "", 502, "proxy")]), "")
        http = "http://app.test/x?y=1"
        self.assertEqual(page_host_problem(http, [("app.test", 80, "/x?y=1", 200, "upstream")]), "")
        # the fetcher already followed every redirect: a 3xx for the document is a different answer (any host)
        for status in (301, 302, 303, 307, 308):
            self.assertIn(f"redirected the browser (HTTP {status})",
                          page_host_problem(http, [("app.test", 80, "/x?y=1", status, "upstream")]))
        for status in (404, 429, 500, 503):
            with self.subTest(status=status):
                self.assertIn(f"HTTP {status}", page_host_problem(http, [("app.test", 80, "/x?y=1", status, "upstream")]))
        self.assertIn("could not load", page_host_problem(http, [("app.test", 80, "/x?y=1", 502, "proxy")]))
        # a failing subresource is not the document
        self.assertEqual(page_host_problem(http, [("app.test", 80, "/x?y=1", 200, "upstream"),
                                                  ("app.test", 80, "/api", 500, "upstream")]), "")
        self.assertEqual(page_host_problem(http, [("app.test", 80, "/x?y=1", 200, "upstream"),
                                                  ("app.test", 80, "/api", 502, "proxy")]), "")
        # the FIRST request for the document is the navigation; a later one (a script fetching it again) is not
        self.assertIn("HTTP 503", page_host_problem(http, [("app.test", 80, "/x?y=1", 503, "upstream"),
                                                           ("app.test", 80, "/x?y=1", 200, "upstream")]))
        self.assertEqual(page_host_problem(http, [("app.test", 80, "/x?y=1", 200, "upstream"),
                                                  ("app.test", 80, "/x?y=1", 503, "upstream")]), "")
        # percent-encoding does not hide the document request
        self.assertIn("HTTP 500", page_host_problem("http://app.test/a%20b/%C3%A9?q=%7E", [
            ("app.test", 80, "/a b/\u00e9?q=~", 500, "upstream")]))
        self.assertIn("HTTP 500", page_host_problem("http://app.test/a b/\u00e9", [
            ("app.test", 80, "/a%20b/%c3%A9", 500, "upstream")]))
        # fail closed: the host was contacted, but the record has no answer for the document (no outcome at all,
        # or only for other paths): not the page
        self.assertIn("gave no answer", page_host_problem(http, [("app.test", 80, "/other", 200, "upstream")]))
        self.assertIn("gave no answer", page_host_problem(http, [], sent=[("app.test", 80, "/x?y=1")]))
        # nothing at all for the page's host and port (an https upgrade by the browser, or a browser sent elsewhere):
        # the plain-http checks never ran, so the DOM is not shown to be the page
        self.assertIn("did not load the page over plain http", page_host_problem(http, []))
        self.assertIn("did not load the page over plain http", page_host_problem(http, [("app.test", 443, "", 200, "upstream")]))
        self.assertIn("did not load the page over plain http", page_host_problem(http, [("app.test", 8080, "/x?y=1", 200, "upstream")]))
        self.assertEqual(page_host_problem("http://app.test", [("app.test", 80, "/", 500, "upstream")]).count("500"), 1)

    def test_the_proxys_own_error_text_is_never_the_page(self):
        text = "fresh-web proxy: cannot connect to app.test:443 (ConnectionRefusedError)"
        for dom in (f"<html><body><pre>{text}</pre></body></html>", f"<html><body>{text}\n</body></html>",
                    f"<html><body><p>Some text. {text} More.</p></body></html>"):
            with self.subTest(dom=dom):
                self.assertIn("proxy's own error", navigation_problem("https://app.test/", REQ_APP, dom))

    def test_a_dom_that_points_to_another_site_is_not_used(self):
        inject = quote('<link rel="canonical" href="https://evil.test/">')
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render(f"https://app.test/?mode=dump&inject={inject}", 20)
        self.assertIn("another site", str(ctx.exception))
        self.assert_no_profiles_left()

    # ---- the page host's own errors, the proxy's error page
    def test_a_connection_the_proxy_could_not_make_is_not_the_page(self):
        echo = EchoServer()
        self.addCleanup(echo.close)
        for scheme in ("https", "http"):
            with self.subTest(scheme=scheme):
                renderer = self.renderer(guard_factory=lambda: FakeGuard(echo.addr, refuse=True))
                with self.assertRaises(RenderError) as ctx:
                    renderer.render(f"{scheme}://public.test/?mode=dump&show=1", 20)
                self.assertIn("proxy could not", str(ctx.exception))
                self.assertTrue(ctx.exception.transient)
        self.assert_no_profiles_left()

    # ---- slow hosts: an empty or half-loaded DOM is not a fact about the page
    def test_a_page_host_that_never_answers_is_a_transient_failure(self):
        shell_fp = ["/static/js/main.abc123.js"]
        with _closing(HangServer()) as srv:
            guard = lambda: FakeGuard(srv.addr)  # noqa: E731
            for fp in (shell_fp, []):
                with self.subTest(fingerprint=fp):
                    # (the fake browser sends the page request and, like Chrome stopped by --timeout, dumps an empty DOM)
                    renderer = self.renderer(guard_factory=guard)
                    try:
                        res = renderer.render("http://public.test/?mode=empty&nowait=1", 20, fp)
                    except RenderError as exc:
                        self.assertTrue(exc.transient, exc)  # never cached as "a different page"
                        self.assertTrue("gave no answer" in str(exc) or "no longer contains" in str(exc), exc)
                    else:
                        self.assertEqual(fp, [])
                        self.assertNotEqual(res.incomplete, "")
        self.assert_no_profiles_left()

    def test_a_browser_that_reached_its_time_limit_is_incomplete(self):
        # Chrome's --timeout makes it dump whatever it has; the fake waits that long and dumps an empty page
        for scheme in ("https", "http"):
            with self.subTest(scheme=scheme), _closing(StatusServer(200, b"ok")) as srv:
                renderer = self.renderer(guard_factory=lambda: FakeGuard(srv.addr))
                url = f"{scheme}://public.test/?mode=stop"
                with self.assertRaises(RenderError) as ctx:
                    renderer.render(url, 5, ["/static/js/main.abc123.js"])
                self.assertTrue(ctx.exception.transient, ctx.exception)
                res = renderer.render(url, 5)
                self.assertIn("time limit", res.incomplete)
        self.assert_no_profiles_left()

    def test_https_upgrades_are_disabled_and_an_upgraded_plain_http_page_is_refused(self):
        feats = next(s for s in browser_args("http://127.0.0.1:1", "p", 5000) if s.startswith("--disable-features="))
        for name in ("HttpsUpgrades", "HttpsFirstBalancedModeAutoEnable", "HttpsFirstModeV2ForTypicallySecureUsers"):
            self.assertIn(name, feats)
        srv = StatusServer(200, b"ok")
        self.addCleanup(srv.sock.close)
        renderer = self.renderer(guard_factory=lambda: FakeGuard(srv.addr))
        # the normal plain-http page (an absolute-form GET at port 80) is checked and rendered as before
        self.assertIn("This text exists", renderer.render("http://public.test/p?mode=dump", 20).html)
        # a browser that loads it over https anyway (CONNECT :443, no port-80 record) is not trusted, and that repeats
        with self.assertRaises(RenderError) as ctx:
            renderer.render("http://public.test/p?mode=dump&upgrade=1", 20)
        self.assertIn("did not load the page over plain http", str(ctx.exception))
        self.assertFalse(ctx.exception.transient)
        # https pages are untouched
        self.assertIn("This text exists", renderer.render("https://public.test/p?mode=dump", 20).html)
        self.assert_no_profiles_left()

    def test_an_empty_dom_is_incomplete_and_a_normal_page_is_not(self):
        # a render that finished cleanly with nothing in it is the page's real (empty) content, not incomplete
        res = self.renderer().render("https://public.test/?mode=empty", 20)
        self.assertEqual(res.incomplete, "")
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render("https://public.test/?mode=empty", 20, ["/static/js/main.abc123.js"])
        self.assertTrue(ctx.exception.transient)
        res = self.renderer().render("https://public.test/?mode=dump", 20)
        self.assertEqual(res.incomplete, "")
        # a complete, non-empty DOM that lacks the shell's tags is a different page, and that repeats
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render("https://public.test/?mode=dump", 20, ["/static/js/main.abc123.js"])
        self.assertIn("no longer contains", str(ctx.exception))
        self.assertFalse(ctx.exception.transient)

    def test_navigation_verdict_transience(self):
        url = "http://app.test/x"
        req = [("app.test", 80)]
        done = [("app.test", 80, "/x", 200, "upstream")]
        other = "<html><body>some other page</body></html>"
        fp = ["/static/app.3f2a.js"]
        self.assertEqual(navigation_verdict(url, req, other, fp, done)[0:2][1], False)
        self.assertEqual(navigation_verdict(url, req, other, fp, done, incomplete=True)[1], True)
        self.assertEqual(navigation_verdict(url, req, other, fp, done, incomplete=False)[1], False)
        # a page that really points elsewhere, or a browser outside the proxy, is never made transient
        self.assertEqual(navigation_verdict(url, req, "<base href='https://evil.test/'>", [], done, incomplete=True)[1],
                         False)
        self.assertEqual(navigation_verdict(url, [], other, fp, done, incomplete=True)[1], False)
        redirected = [("app.test", 80, "/x", 302, "upstream")]
        self.assertEqual(navigation_verdict(url, req, other, [], redirected)[1], False)
        self.assertEqual(navigation_verdict(url, req, other, [], redirected, incomplete=True)[1], True)
        # the proxy's own refusals and a host that errors or does not answer are transient on their own
        for outcomes in ([("app.test", 80, "/x", 502, "proxy")], [("app.test", 80, "/x", 503, "upstream")], []):
            self.assertEqual(navigation_verdict(url, req, other, [], outcomes, sent=[("app.test", 80, "/x")])[1], True)

    def test_the_proxy_tells_which_requests_got_no_answer(self):
        with _closing(HangServer()) as hang, _closing(StatusServer(200, b"ok")) as ok:
            guard = FakeGuard(hang.addr)
            with GuardProxy(guard, connect_timeout=2, idle_timeout=5) as proxy:
                s1 = socket.create_connection(("127.0.0.1", proxy.port))
                s1.sendall(b"GET http://public.test/slow HTTP/1.1\r\nHost: public.test\r\n\r\n")
                deadline = time.monotonic() + 5
                while not proxy.sent and time.monotonic() < deadline:
                    time.sleep(0.02)
                time.sleep(0.2)
                self.assertEqual(proxy.unanswered(), [("public.test", 80, "/slow")])
                guard.upstream = ok.addr  # answered requests are not listed
                s2 = socket.create_connection(("127.0.0.1", proxy.port))
                s2.sendall(b"GET http://public.test/fast HTTP/1.1\r\nHost: public.test\r\n\r\n")
                s2.settimeout(5)
                self.assertIn(b"200", s2.recv(4096))
                self.assertEqual(proxy.unanswered(), [("public.test", 80, "/slow")])
                s1.close()
                s2.close()

    def test_a_page_host_that_resolves_to_a_private_address_later_is_not_the_page(self):
        # DNS rebinding between the fetch and the render: the proxy answers "blocked: ..." with 403
        for scheme in ("https", "http"):
            with self.subTest(scheme=scheme):
                with self.assertRaises(RenderError) as ctx:
                    self.renderer().render(f"{scheme}://rebind.test/?mode=dump&show=1", 20)
                self.assertIn("proxy could not", str(ctx.exception))

    def test_an_http_error_page_from_the_page_host_is_not_the_page(self):
        for status in (404, 429, 500, 503):
            with self.subTest(status=status), _closing(StatusServer(status)) as srv:
                renderer = self.renderer(guard_factory=lambda: FakeGuard(srv.addr))
                with self.assertRaises(RenderError) as ctx:
                    renderer.render("http://public.test/?mode=dump&show=1", 20)
                self.assertIn(f"HTTP {status}", str(ctx.exception))
                self.assertTrue(ctx.exception.transient)
        # success is fine; a redirect of the document is not (fresh-web's fetch already followed them all)
        with _closing(StatusServer(200, b"ok")) as srv:
            res = self.renderer(guard_factory=lambda: FakeGuard(srv.addr)).render("http://public.test/?mode=dump", 20)
            self.assertIn("This text exists only after JavaScript ran", res.html)
            self.assertEqual(res.incomplete, "")
        for status in (301, 302, 307):
            location = b"Location: http://other.test/x\r\n"
            with self.subTest(status=status), _closing(StatusServer(status, b"", location)) as srv:
                renderer = self.renderer(guard_factory=lambda: FakeGuard(srv.addr))
                with self.assertRaises(RenderError) as ctx:
                    renderer.render("http://public.test/?mode=dump&show=1", 20)
                self.assertIn("redirected the browser", str(ctx.exception))
                self.assertFalse(ctx.exception.transient)  # a complete render that was sent elsewhere will repeat
        self.assert_no_profiles_left()

    def test_the_proxy_marker_in_the_dom_is_never_accepted(self):
        # whatever the outcomes say, a DOM carrying the proxy's error text is the error page, not the page
        inject = quote("<p>fresh-web proxy: cannot connect to public.test:443 (ConnectionRefusedError)</p>")
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render(f"https://public.test/?mode=dump&inject={inject}", 20)
        self.assertIn("proxy's own error text", str(ctx.exception))

    # ---- the browser did not use the proxy
    def test_a_browser_that_ignores_the_proxy_is_not_used(self):
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render("https://app.test/?mode=dump&noproxy=1", 20)
        self.assertIn("did not go through the guard proxy", str(ctx.exception))
        self.assertFalse(ctx.exception.transient)
        self.assert_no_profiles_left()

    # ---- browser policies that replace the proxy
    def test_proxy_policies_disable_rendering(self):
        win = lambda present: (lambda hive, key: present.get((hive, key), []))  # noqa: E731
        chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        for names in (["ProxyMode"], ["ProxyServer"], ["ProxySettings"], ["ProxyPacUrl"], ["Homepage", "proxymode"]):
            with self.subTest(names=names):
                for hive in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
                    got = proxy_policy_problem(chrome, "win32", registry=win({(hive, r"SOFTWARE\Policies\Google\Chrome"):
                                                                              names}))
                    self.assertIn("a browser policy sets the proxy", got)
                    self.assertIn("Policies", got)
        got = proxy_policy_problem(edge, "win32", registry=win({("HKEY_LOCAL_MACHINE", r"SOFTWARE\Policies\Microsoft\Edge"):
                                                                ["ProxyMode"]}))
        self.assertIn("policy", got)
        # other policies do not count
        self.assertEqual(proxy_policy_problem(chrome, "win32", registry=win(
            {("HKEY_LOCAL_MACHINE", r"SOFTWARE\Policies\Google\Chrome"): ["HomepageLocation", "ProxyBypassList"]})), "")
        self.assertEqual(proxy_policy_problem(chrome, "win32", registry=win({})), "")
        # a proxy policy of ANY known Chromium-family browser counts, whatever the binary is (Chromium's chrome.exe,
        # a Brave or Vivaldi set with FRESH_WEB_BROWSER, a renamed file)
        for key in (r"Google\Chrome", "Chromium", r"Microsoft\Edge", r"BraveSoftware\Brave", "Vivaldi"):
            for binary in (chrome, edge, r"C:\Program Files\Chromium\Application\chrome.exe",
                           r"C:\Users\u\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe",
                           r"C:\Tools\whatever.exe"):
                with self.subTest(key=key, binary=binary):
                    got = proxy_policy_problem(binary, "win32", registry=win(
                        {("HKEY_CURRENT_USER", "SOFTWARE\\Policies\\" + key): ["ProxyServer"]}))
                    self.assertIn("a browser policy sets the proxy", got)
        asked = []
        proxy_policy_problem(chrome, "win32", registry=lambda hive, key: asked.append((hive, key)) or [])
        self.assertEqual(sorted({k for _h, k in asked}), sorted(render_mod._WIN_POLICY_KEYS))
        self.assertEqual({h for h, _k in asked}, {"HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"})

    def test_proxy_policy_files_on_linux(self):
        def run(browser, content, name="managed.json"):
            with temp_dir() as d:
                path = os.path.join(d, name)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(content)
                return proxy_policy_problem(browser, "linux", policy_files=lambda directory: [path])

        self.assertIn("ProxyMode", run("/usr/bin/google-chrome", '{"ProxyMode": "direct"}'))
        self.assertIn("ProxyServer", run("/usr/bin/chromium", '{"HomepageLocation": "x", "ProxyServer": "p:1"}'))
        self.assertIn("ProxyMode", run("/usr/bin/brave-browser", '{"ProxyMode": "direct"}'))
        asked = []
        proxy_policy_problem("/usr/bin/anything", "linux", policy_files=lambda d: asked.append(d) or [])
        self.assertEqual(asked, ["/etc/opt/chrome/policies/managed", "/etc/chromium/policies/managed",
                                 "/etc/chromium-browser/policies/managed", "/etc/opt/edge/policies/managed",
                                 "/etc/brave/policies/managed"])
        self.assertEqual(run("/usr/bin/google-chrome", '{"HomepageLocation": "x"}'), "")
        self.assertEqual(run("/usr/bin/google-chrome", "not json"), "")
        self.assertEqual(run("/usr/bin/google-chrome", "[1, 2]"), "")
        # macOS is not inspected (documented), a missing directory is no policy
        self.assertEqual(proxy_policy_problem("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "darwin"), "")
        self.assertEqual(proxy_policy_problem("/usr/bin/google-chrome", "linux",
                                              policy_files=lambda directory: []), "")

    def test_a_policy_makes_the_browser_unavailable_with_a_note_for_doctor(self):
        with temp_dir() as d:
            fake = os.path.join(d, "chrome.exe")
            with open(fake, "w") as fh:
                fh.write("x")
            renderer = Renderer(tmp_root=d, env={"FRESH_WEB_BROWSER": fake},
                                policy_check=lambda path: "a browser policy sets the proxy (test: ProxyMode)")
            self.assertFalse(renderer.available())
            self.assertIn("a browser policy sets the proxy", renderer.discovery().problem)
            self.assertIn("so no page is rendered", renderer.problem())
            with self.assertRaises(RenderError) as ctx:
                renderer.render("https://app.test/", 5)
            self.assertFalse(ctx.exception.transient)
            ok = Renderer(tmp_root=d, env={"FRESH_WEB_BROWSER": fake}, policy_check=lambda path: "")
            self.assertTrue(ok.available())
            self.assertEqual(ok.problem(), "")
        # the fake command of the tests is never subjected to the policy check
        self.assertTrue(Renderer(command=FAKE_BROWSER, policy_check=lambda p: "x").available())

    # ---- budget and Windows fallbacks
    def test_a_profile_directory_that_cannot_be_created_is_a_render_error(self):
        renderer = self.renderer()
        renderer.discovery()
        renderer._prepare()
        with mock.patch.object(render_mod.tempfile, "mkdtemp", side_effect=PermissionError("denied")):
            with self.assertRaises(RenderError) as ctx:
                renderer.render("https://app.test/?mode=dump", 20)
        self.assertIn("cannot create the browser profile directory", str(ctx.exception))
        self.assert_no_profiles_left()

    def test_taskkill_is_skipped_when_a_job_object_exists(self):
        def tree(job):
            proc = mock.Mock()
            proc.poll.return_value = None
            proc.pid = 4242
            return render_mod._Tree(proc, job)

        with mock.patch.object(os, "name", "nt"), mock.patch.object(render_mod.subprocess, "run") as run:
            job = mock.Mock()
            tree(job).kill(time.monotonic() + 5)
            job.terminate.assert_called_once()
            run.assert_not_called()  # the job kills everything in it at once; taskkill would only race it
            tree(None).kill(time.monotonic() + 5)
            self.assertEqual(run.call_count, 1)
            self.assertIn("taskkill", run.call_args[0][0][0].lower())
            self.assertEqual(run.call_args[0][0][1:], ["/T", "/F", "/PID", "4242"])

    def test_kill_waits_share_one_deadline(self):
        class Stuck:
            pid = 1
            returncode = None

            def poll(self):
                return None

            def kill(self):
                pass

            def wait(self, timeout=None):
                time.sleep(timeout)
                raise subprocess.TimeoutExpired("x", timeout)

        started = time.monotonic()
        with mock.patch.object(render_mod.os, "killpg", create=True), \
                mock.patch.object(render_mod.subprocess, "run", side_effect=lambda *a, **k: time.sleep(k["timeout"])):
            render_mod._Tree(Stuck()).kill(started + 0.5)
        self.assertLess(time.monotonic() - started, 1.0)  # not 5 s of taskkill plus 3 s of waiting

    def test_the_proxy_is_stopped_in_the_background_when_it_is_slow(self):
        real_stop = GuardProxy.stop

        def slow_stop(proxy):
            time.sleep(2.0)
            real_stop(proxy)

        started = time.monotonic()
        with mock.patch.object(GuardProxy, "stop", slow_stop):
            res = self.renderer().render("https://app.test/?mode=dump", 3)
        self.assertIn("This text exists only after JavaScript ran", res.html)
        self.assertLess(time.monotonic() - started, 3 + 0.5)

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_windows_job_assignment_failure_falls_back_to_taskkill(self):
        class RefusingJob:
            closed = False

            def assign(self, proc):
                raise OSError("access denied (nested job)")

            def terminate(self):
                raise AssertionError("no job to terminate")

            def close(self):
                RefusingJob.closed = True

        with mock.patch.object(render_mod, "_WinJob", RefusingJob):
            tree = render_mod._start_browser([sys.executable, "-c", "import time; time.sleep(60)"], self.root)
        try:
            self.assertTrue(RefusingJob.closed)
            self.assertIsNone(tree._job)  # no job: the tree is killed with taskkill /T
            self.assertTrue(_alive(tree.proc.pid))  # it was resumed, not left suspended
            tree.kill(time.monotonic() + 5)
            self.assertFalse(_alive(tree.proc.pid))
        finally:
            tree.kill(time.monotonic() + 5)
            tree.close()
            tree.proc.stdout.close()

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_windows_resume_failure_kills_the_suspended_browser(self):
        job = mock.Mock()
        started = []
        real_popen = subprocess.Popen

        def popen(*a, **k):
            proc = real_popen(*a, **k)
            started.append(proc)
            return proc

        with mock.patch.object(render_mod, "_WinJob", return_value=job), \
                mock.patch.object(render_mod, "_resume_process", side_effect=OSError("resume refused")), \
                mock.patch.object(render_mod.subprocess, "Popen", popen):
            with self.assertRaises(OSError):
                render_mod._start_browser([sys.executable, "-c", "import time; time.sleep(60)"], self.root)
        job.assign.assert_called_once()
        job.terminate.assert_called()
        job.close.assert_called()
        self.assertEqual(len(started), 1)
        deadline = time.monotonic() + 5
        while _alive(started[0].pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(_alive(started[0].pid))
        started[0].stdout.close()

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_windows_without_a_job_object_still_starts_the_browser(self):
        with mock.patch.object(render_mod, "_WinJob", side_effect=OSError("no jobs here")):
            tree = render_mod._start_browser([sys.executable, "-c", "print('hi')"], self.root)
        try:
            self.assertIsNone(tree._job)
            self.assertEqual(tree.proc.stdout.read().strip(), b"hi")
        finally:
            tree.kill(time.monotonic() + 5)
            tree.close()
            tree.proc.stdout.close()

    def test_timeout_kills_the_whole_process_tree(self):
        pidfile = os.path.join(self.root, "pids.txt")
        started = time.monotonic()
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render(f"https://app.test/?mode=hang&pidfile={quote(pidfile)}", 4)
        elapsed = time.monotonic() - started
        self.assertIn("did not finish", str(ctx.exception))
        self.assertLess(elapsed, 4 + 1.5)  # the whole call, kill and cleanup included, fits the budget (+ a grace)
        with open(pidfile) as fh:
            pids = [int(p) for p in fh.read().split()]
        os.remove(pidfile)
        self.assertEqual(len(pids), 2)
        deadline = time.monotonic() + 10
        while any(_alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse([p for p in pids if _alive(p)], "browser or its child survived the kill")
        self.assert_no_profiles_left()

    def test_complete_dump_from_a_browser_slow_to_exit_is_used(self):
        res = self.renderer().render("https://app.test/?mode=slowexit", 4)
        self.assertIn("slow to exit", res.html)
        self.assert_no_profiles_left()

    def test_output_is_capped(self):
        res = self.renderer(max_bytes=100_000).render("https://app.test/?mode=big", 20)
        self.assertTrue(res.truncated)
        self.assertLessEqual(len(res.html.encode("utf-8")), 100_000)
        self.assert_no_profiles_left()

    @unittest.skipUnless(os.name == "nt", "the memory cap is a Windows job limit")
    def test_memory_cap_fails_the_render(self):
        # the fake browser starts a child that tries to allocate 512 MB: the cap holds for the whole tree
        with self.assertRaises(RenderError) as ctx:
            self.renderer(max_memory_mb=256).render("https://app.test/?mode=mem&alloc=512", 20)
        self.assertIn("256 MB of memory", str(ctx.exception))
        self.assertFalse(ctx.exception.transient)
        self.assert_no_profiles_left()
        res = self.renderer(max_memory_mb=256).render("https://app.test/?mode=mem&alloc=16", 20)
        self.assertIn("too much memory", res.html)
        res = self.renderer(max_memory_mb=0).render("https://app.test/?mode=mem&alloc=512", 20)
        self.assertIn("too much memory", res.html)

    def test_no_job_means_no_memory_verdict(self):
        self.assertFalse(render_mod._Tree(mock.Mock(), None).memory_exceeded())

    @unittest.skipUnless(os.name == "nt", "Windows job objects")
    def test_memory_cap_reaches_the_job(self):
        with mock.patch.object(render_mod, "_WinJob") as job, \
                mock.patch.object(render_mod.subprocess, "Popen", side_effect=OSError("no start")):
            with self.assertRaises(OSError):
                render_mod._start_browser(["x"], self.root, 64 << 20)
            job.assert_called_once_with(64 << 20)

    def test_failures_are_render_errors(self):
        with self.assertRaises(RenderError):
            self.renderer().render("https://app.test/?mode=fail", 20)
        with self.assertRaises(RenderError):
            self.renderer(command=[os.path.join(self.root, "no-such-browser.exe")]).render("https://app.test/", 20)
        missing = Renderer(tmp_root=self.root, env={"PATH": ""}, browser_path=os.path.join(self.root, "nope.exe"))
        self.assertFalse(missing.available())
        with self.assertRaises(RenderError):
            missing.render("https://app.test/", 5)
        self.assert_no_profiles_left()

    def test_stale_profiles_are_swept(self):
        root = user_profile_root(self.root)
        old = os.path.join(root, "fresh-web-browser-old")
        new = os.path.join(root, "fresh-web-browser-new")
        other = os.path.join(root, "unrelated")
        for d in (old, new, other):
            os.makedirs(os.path.join(d, "Default"))
        past = time.time() - 7200
        os.utime(old, (past, past))
        self.assertEqual(sweep_stale_profiles(root), 1)
        self.assertEqual(sorted(os.listdir(root)), ["fresh-web-browser-new", "unrelated"])

    def test_sweep_makes_one_attempt_and_leaves_symlinks_and_files_alone(self):
        root = user_profile_root(self.root)
        old = os.path.join(root, "fresh-web-browser-old")
        os.makedirs(old)
        victim = os.path.join(self.root, "victim")
        os.makedirs(victim)
        with open(os.path.join(victim, "keep.txt"), "w") as fh:
            fh.write("x")
        link = os.path.join(root, "fresh-web-browser-link")
        try:
            os.symlink(victim, link, target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            link = None
        plain = os.path.join(root, "fresh-web-browser-file")
        with open(plain, "w") as fh:
            fh.write("x")
        past = time.time() - 7200
        for path in (old, plain):
            os.utime(path, (past, past))
        if link and os.utime in os.supports_follow_symlinks:   # Windows cannot date a link itself
            os.utime(link, (past, past), follow_symlinks=False)
        calls = []
        real = render_mod._remove_tree

        def spy(path, attempts=25, until=None):
            calls.append((os.path.basename(path), attempts))
            return real(path, attempts, until)

        render_mod._remove_tree = spy
        try:
            self.assertEqual(sweep_stale_profiles(root), 1)
        finally:
            render_mod._remove_tree = real
        self.assertEqual(calls, [("fresh-web-browser-old", 1)])
        self.assertTrue(os.path.exists(os.path.join(victim, "keep.txt")))
        self.assertTrue(os.path.exists(plain))

    @unittest.skipIf(os.name == "nt", "POSIX ownership and symlink checks")
    def test_user_directory_must_be_a_private_real_directory_of_ours(self):
        path = user_profile_root(self.root)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(path).st_uid, os.getuid())
        os.chmod(path, 0o755)
        fallback = user_profile_root(self.root)  # not private any more: a fresh private directory instead
        self.assertNotEqual(fallback, path)
        self.assertEqual(os.stat(fallback).st_mode & 0o777, 0o700)
        os.chmod(path, 0o700)
        os.rmdir(path)
        target = os.path.join(self.root, "elsewhere")
        os.makedirs(target)
        os.symlink(target, path)
        fallback = user_profile_root(self.root)  # a symlink is never followed or used
        self.assertNotIn(fallback, (path, target))
        self.assertEqual(os.listdir(target), [])
        self.assertTrue(os.path.isdir(fallback) and not os.path.islink(fallback))

    def test_a_directory_pre_created_by_someone_else_does_not_block_rendering(self):
        # (works on every platform: the name is taken by a plain file, which is not a usable directory)
        blocker = os.path.join(self.root, os.path.basename(user_profile_root(self.root)))
        os.rmdir(blocker)
        with open(blocker, "w") as fh:
            fh.write("squatter")
        res = self.renderer().render("https://app.test/?mode=dump", 20)
        self.assertIn("This text exists only after JavaScript ran", res.html)
        with open(blocker) as fh:
            self.assertEqual(fh.read(), "squatter")
        # the fallback mkdtemp root does not stay behind
        self.assertEqual(os.listdir(self.root), [os.path.basename(blocker)])

    def test_the_fallback_root_is_removed_when_unused_and_made_again(self):
        blocker = os.path.join(self.root, os.path.basename(user_profile_root(self.root)))
        os.rmdir(blocker)
        with open(blocker, "w") as fh:
            fh.write("squatter")
        renderer = self.renderer()
        for _ in range(2):
            res = renderer.render("https://app.test/?mode=dump", 20)
            self.assertIn("This text exists only after JavaScript ran", res.html)
            self.assertEqual(os.listdir(self.root), [os.path.basename(blocker)])
        # a render that fails before it gets a slot also lets go of it
        renderer._slots.acquire()
        renderer._slots.acquire()
        with self.assertRaises(RenderError):
            renderer.render("https://app.test/?mode=dump", 2.5)
        self.assertEqual(os.listdir(self.root), [os.path.basename(blocker)])

    def test_stale_fallback_roots_are_swept_by_later_processes(self):
        who = os.path.basename(user_profile_root(self.root))[len("fresh-web-"):]
        old = os.path.join(self.root, f"fresh-web-{who}-abcd1234")
        new = os.path.join(self.root, f"fresh-web-{who}-wxyz5678")
        other = os.path.join(self.root, f"fresh-web-{who}x-abcd1234")  # not this user's name
        plain = os.path.join(self.root, f"fresh-web-{who}-abcd9999")
        for d in (old, new, other):
            os.makedirs(os.path.join(d, "fresh-web-browser-x"))
        with open(plain, "w") as fh:
            fh.write("a file is left alone")
        self.assertTrue(all(is_fallback_root(d) for d in (old, new, plain)))
        self.assertFalse(is_fallback_root(user_profile_root(self.root)) or is_fallback_root(other))
        stale = time.time() - 7200
        for d in (old, other, plain):
            os.utime(d, (stale, stale))
        self.assertEqual(sweep_fallback_roots(self.root, keep=""), 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new) and os.path.exists(other) and os.path.exists(plain))
        os.utime(new, (stale, stale))
        self.assertEqual(sweep_fallback_roots(self.root, keep=new), 0)  # the one in use is kept
        # and a renderer that has to fall back sweeps them on its first render
        blocker = os.path.join(self.root, os.path.basename(user_profile_root(self.root)))
        os.rmdir(blocker)
        with open(blocker, "w") as fh:
            fh.write("squatter")
        self.renderer().render("https://app.test/?mode=dump", 20)
        self.assertFalse(os.path.exists(new))

    def test_user_directory_is_created_per_user(self):
        path = user_profile_root(self.root)
        self.assertEqual(os.path.dirname(path), self.root)
        self.assertTrue(os.path.basename(path).startswith("fresh-web-"))
        self.assertEqual(user_profile_root(self.root), path)

    def test_the_sweep_runs_before_a_slot_is_taken(self):
        root = user_profile_root(self.root)
        old = os.path.join(root, "fresh-web-browser-old")
        os.makedirs(old)
        past = time.time() - 7200
        os.utime(old, (past, past))
        r = self.renderer()
        for _ in range(2):
            r._slots.acquire()  # both render slots are busy
        with self.assertRaises(RenderError) as ctx:
            r.render("https://app.test/?mode=dump", 3)
        self.assertIn("timed out waiting", str(ctx.exception))
        self.assertFalse(os.path.exists(old))

    def test_slow_profile_deletion_continues_in_the_background(self):
        calls = []
        real = render_mod._remove_tree
        locked = {"n": 0}

        def stuck(path, attempts=25, until=None):
            calls.append((attempts, until is not None))
            locked["n"] += 1
            return real(path, attempts, until) if locked["n"] > 1 else False

        profile = os.path.join(user_profile_root(self.root), "fresh-web-browser-x")
        os.makedirs(profile)
        render_mod._remove_tree = stuck
        try:
            started = time.monotonic()
            render_mod._finish_profile(profile, time.monotonic() + 1)
            self.assertLess(time.monotonic() - started, 1.5)
            deadline = time.monotonic() + 5
            while os.path.exists(profile) and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            render_mod._remove_tree = real
        self.assertFalse(os.path.exists(profile))
        self.assertEqual(calls, [(25, True), (25, False)])


# ---------------------------------------------------------------------------- reader wiring
SPA = shell('<noscript>You need to enable JavaScript to run this app.</noscript><div id="root"></div>',
            '<script defer src="/static/js/main.js"></script>').encode()
NORMAL = shell(f"<article><h1>Normal page</h1>{ARTICLE}</article><script src='/static/js/main.js'></script>").encode()
HTML = {"Content-Type": "text/html; charset=utf-8"}


class FakeRenderer:
    def __init__(self, html="", error=None, available=True, refused=0, blocked=None, transient=True, problem="",
                 incomplete=""):
        self.html, self.error, self._available, self.refused = html, error, available, refused
        self.incomplete = incomplete
        self.blocked = blocked
        self.transient = transient
        self._problem = problem
        self.calls = []
        self.known_targets = []

    def available(self):
        return self._available

    def problem(self):
        return self._problem

    def render(self, url, timeout, fingerprint=(), known_targets=()):
        self.calls.append((url, timeout))
        self.fingerprints = list(fingerprint)
        self.known_targets = list(known_targets)
        if self.error:
            raise RenderError(self.error, transient=self.transient)
        return Rendered(self.html, "Chrome", self.refused, False, blocked=self.blocked, incomplete=self.incomplete)


class ReaderWiringTests(unittest.TestCase):
    def reader(self, routes, renderer):
        return Reader(test_config(), FakeFetcher(routes), DiskCache(None, enabled=False), renderer)

    def test_app_shell_is_rendered(self):
        fake = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"), refused=3)
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertEqual(fake.calls[0][0], "https://spa.test/")
        self.assertEqual(fake.fingerprints, ["/static/js/main.js"])  # the browser's DOM must still hold these tags
        self.assertEqual(fake.known_targets, [])
        self.assertLessEqual(fake.calls[0][1], 5.0)
        self.assertGreater(fake.calls[0][1], 4.0)
        self.assertIn("A genuine paragraph", page.text)
        self.assertEqual(page.title, "App")
        self.assertTrue(any("headless Chrome" in n and "3 request(s)" in n for n in page.notes), page.notes)
        self.assertFalse(any("may be incomplete" in n for n in page.notes), page.notes)

    def test_the_refusal_note_counts_only_non_public_refusals(self):
        fake = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"), refused=4, blocked=1)
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertTrue(any("1 request(s) to non-public addresses" in n for n in page.notes), page.notes)
        fake = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"), refused=4, blocked=0)
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertFalse(any("non-public" in n for n in page.notes), page.notes)

    def test_render_gets_only_the_time_left_after_the_fetch(self):
        from fresh_web.fetcher import Response

        def slow(url, **kw):
            time.sleep(0.6)
            return Response(url, url, 200, {"content-type": "text/html"}, SPA)

        fake = FakeRenderer(shell(ARTICLE))
        self.reader({"https://spa.test/": slow}, fake).read("https://spa.test/", timeout=3.0)
        self.assertLessEqual(fake.calls[0][1], 3.0 - 0.6 + 0.05)
        self.assertGreater(fake.calls[0][1], 1.5)

    def test_domain_scope_disables_rendering(self):
        fake = FakeRenderer(shell(ARTICLE))
        r = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake)
        page = r.read("https://spa.test/", url_check=lambda u: None)
        self.assertEqual(fake.calls, [])
        self.assertTrue(any("not rendered" in n and "include_domains" in n for n in page.notes), page.notes)
        self.assertNotIn("A genuine paragraph", page.text)
        r.read("https://spa.test/")  # the same URL without a scope renders as before
        self.assertEqual(len(fake.calls), 1)

    def test_scoped_and_unscoped_reads_do_not_share_cache_entries(self):
        with temp_dir() as d:
            from pathlib import Path

            fake = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"))
            r = Reader(test_config(cache_enabled=True), FakeFetcher({"https://spa.test/": (200, HTML, SPA)}),
                       DiskCache(Path(d)), fake)
            self.assertIn("A genuine paragraph", r.read("https://spa.test/").text)  # rendered, cached
            scoped = r.read("https://spa.test/", url_check=lambda u: None)
            self.assertNotIn("A genuine paragraph", scoped.text)  # not served the rendered entry

    def cached_run(self, fake, reads=2, url="https://spa.test/"):
        from pathlib import Path

        with temp_dir() as d:
            fetcher = FakeFetcher({"https://spa.test/": (200, HTML, SPA)})
            r = Reader(test_config(cache_enabled=True), fetcher, DiskCache(Path(d)), fake)
            pages = [r.read(url) for _ in range(reads)]
            return pages, len(fetcher.calls)

    def test_transient_render_failures_are_not_cached_but_successful_ones_are(self):
        for fake in (FakeRenderer(error="the browser did not finish within 5s"),
                     FakeRenderer(error="other pages are being rendered; timed out waiting"),
                     FakeRenderer(error="the proxy could not connect to the page's host; its text is not used")):
            with self.subTest(error=fake.error):
                pages, fetches = self.cached_run(fake)
                self.assertEqual(fetches, 2)
                self.assertFalse(any("served from cache" in n for p in pages for n in p.notes))
        ok = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"))
        pages, fetches = self.cached_run(ok)
        self.assertEqual(fetches, 1)
        self.assertEqual(len(ok.calls), 1)
        self.assertIn("served from cache", pages[1].notes)
        pages, fetches = self.cached_run(FakeRenderer(shell("<div id=root></div>")))  # "no more text" is a result
        self.assertEqual(fetches, 1)

    def test_deterministic_render_failures_are_cached_with_their_note(self):
        for fake in (FakeRenderer(error="the page is on a private address", transient=False),
                     FakeRenderer(error="the rendered page points to another site (<base>); its text is not used",
                                  transient=False)):
            with self.subTest(error=fake.error):
                pages, fetches = self.cached_run(fake, reads=3)
                self.assertEqual(fetches, 1)  # the second and third read come from the cache: no refetch, no Chrome
                self.assertLessEqual(len(fake.calls), 1)
                self.assertIn("served from cache", pages[2].notes)
                self.assertTrue(any("may be incomplete" in n for n in pages[2].notes), pages[2].notes)

    def test_outcomes_that_depend_on_this_machine_are_not_cached(self):
        # "no Chrome found" / "a policy sets the proxy" must not outlive installing Chrome or removing the policy
        for fake in (FakeRenderer(available=False),
                     FakeRenderer(available=False, problem="a browser policy sets the proxy (x); no page is rendered")):
            with self.subTest(problem=fake._problem):
                pages, fetches = self.cached_run(fake, reads=3)
                self.assertEqual(fetches, 3)
                self.assertFalse(any("served from cache" in n for p in pages for n in p.notes))
                self.assertTrue(all(any("may be incomplete" in n for n in p.notes) for p in pages))
        # after Chrome is installed the same URL renders
        from pathlib import Path

        with temp_dir() as d:
            fake = FakeRenderer(available=False)
            r = Reader(test_config(cache_enabled=True), FakeFetcher({"https://spa.test/": (200, HTML, SPA)}),
                       DiskCache(Path(d)), fake)
            self.assertNotIn("A genuine paragraph", r.read("https://spa.test/").text)
            fake._available = True
            fake.html = shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>")
            self.assertIn("A genuine paragraph", r.read("https://spa.test/").text)

    def test_a_render_that_did_not_finish_loading_is_not_cached_as_no_more_text(self):
        empty = shell("<div id=root></div>")
        for incomplete in ("the browser reached its time limit before the page finished loading",
                           "a request of the page got no answer", "the rendered page is empty"):
            with self.subTest(incomplete=incomplete):
                fake = FakeRenderer(empty, incomplete=incomplete)
                pages, fetches = self.cached_run(fake, reads=2)
                self.assertEqual(fetches, 2)  # tried again, not served from the cache
                self.assertEqual(len(fake.calls), 2)
                self.assertTrue(any("produced no more text" in n and "may be temporary" in n for n in pages[0].notes),
                                pages[0].notes)
                self.assertFalse(any("served from cache" in n for p in pages for n in p.notes))
        # a complete render with no more text is still a result
        pages, fetches = self.cached_run(FakeRenderer(empty), reads=2)
        self.assertEqual(fetches, 1)
        self.assertFalse(any("temporary" in n for n in pages[0].notes))

    def test_an_incomplete_render_that_added_text_is_noted_and_not_cached(self):
        why = "a request of the page got no answer"
        fake = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"), incomplete=why)
        pages, fetches = self.cached_run(fake, reads=2)
        self.assertEqual(fetches, 2)
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("A genuine paragraph", pages[0].text)
        self.assertIn(f"rendered page may be incomplete: {why}", pages[0].notes)
        self.assertFalse(any("served from cache" in n for p in pages for n in p.notes))
        # a complete render is cached and carries no such note
        ok = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"))
        pages, fetches = self.cached_run(ok, reads=2)
        self.assertEqual(fetches, 1)
        self.assertFalse(any("rendered page may be incomplete" in n for p in pages for n in p.notes))

    def test_an_unusable_browser_is_explained_in_the_note(self):
        fake = FakeRenderer(available=False, problem="a browser policy sets the proxy (HKLM ...: ProxyMode); it would "
                                                    "override fresh-web's proxy, so no page is rendered")
        pages, _ = self.cached_run(fake, reads=1)
        self.assertTrue(any("not rendered: a browser policy sets the proxy" in n for n in pages[0].notes), pages[0].notes)

    def test_the_shells_own_targets_are_passed_to_the_renderer(self):
        spa = shell('<div id="root"></div>', '<link rel="canonical" href="https://www.brand.test/p">'
                    '<script defer src="/static/js/main.js"></script>').encode()
        fake = FakeRenderer(shell(ARTICLE))
        self.reader({"https://spa.test/": (200, HTML, spa)}, fake).read("https://spa.test/")
        self.assertEqual(fake.known_targets, ["https://www.brand.test/p"])

    def test_scoped_and_render_off_reads_have_separate_cache_entries(self):
        from pathlib import Path

        with temp_dir() as d:
            cache = DiskCache(Path(d))
            fetcher = FakeFetcher({"https://spa.test/": (200, HTML, SPA)})
            off = Reader(test_config(cache_enabled=True), fetcher, cache, None)
            scoped = Reader(test_config(cache_enabled=True), fetcher, cache, FakeRenderer(shell(ARTICLE)))
            first = off.read("https://spa.test/")
            self.assertTrue(any("does not run JS" in n for n in first.notes), first.notes)
            second = scoped.read("https://spa.test/", url_check=lambda u: None)
            self.assertTrue(any("not rendered" in n and "include_domains" in n for n in second.notes), second.notes)
            self.assertFalse(any("served from cache" in n for n in second.notes), second.notes)
            self.assertEqual(len(fetcher.calls), 2)

    def test_normal_pages_never_touch_the_renderer(self):
        class Untouchable:
            def __getattr__(self, name):
                raise AssertionError(f"renderer.{name} used for a normal page")

        r = self.reader({"https://n.test/": (200, HTML, NORMAL),
                         "https://short.test/": (200, HTML, shell("<h1>Hi</h1><p>Short but real.</p>").encode()),
                         "https://t.test/": (200, {"Content-Type": "text/plain"}, b"plain")}, Untouchable())
        self.assertIn("Normal page", r.read("https://n.test/").text)
        self.assertIn("Short but real", r.read("https://short.test/").text)
        self.assertEqual(r.read("https://t.test/").text, "plain")

    def test_no_browser_gives_a_hint(self):
        fake = FakeRenderer(available=False)
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertEqual(fake.calls, [])
        self.assertTrue(any("FRESH_WEB_BROWSER" in n for n in page.notes), page.notes)

    def test_render_failure_keeps_the_fetched_text(self):
        fake = FakeRenderer(error="the browser did not finish within 5s")
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertTrue(any("failed (the browser did not finish" in n for n in page.notes), page.notes)

    def test_render_without_more_text_is_not_used(self):
        fake = FakeRenderer(shell("<div id=root></div>"))
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(any("produced no more text" in n for n in page.notes), page.notes)

    def test_challenge_pages_and_errors_are_not_rendered(self):
        challenge = shell("<div id=root></div><script src='/cdn-cgi/challenge-platform/main.js'></script>",
                          "<title>Just a moment...</title>").encode()
        fake = FakeRenderer(shell(ARTICLE))
        r = self.reader({"https://c.test/": (200, HTML, challenge), "https://e.test/": (404, HTML, SPA)}, fake)
        r.read("https://c.test/")
        from fresh_web.fetcher import FetchError

        with self.assertRaises(FetchError):
            r.read("https://e.test/")
        self.assertEqual(fake.calls, [])

    def test_render_off_keeps_the_old_note(self):
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, None).read("https://spa.test/")
        self.assertTrue(any("does not run JS" in n for n in page.notes), page.notes)

    def test_renders_the_final_url_after_redirects(self):
        from fresh_web.fetcher import Response

        def redirected(url, **kw):
            return Response(url, "https://spa.test/app/", 200, {"content-type": "text/html"}, SPA,
                            redirects=["https://spa.test/app/"])

        fake = FakeRenderer(shell(ARTICLE))
        self.reader({"https://spa.test/": redirected}, fake).read("https://spa.test/")
        self.assertEqual(fake.calls[0][0], "https://spa.test/app/")

    def test_end_to_end_with_the_fake_browser(self):
        with temp_dir() as root:
            echo = EchoServer()
            self.addCleanup(echo.close)
            renderer = Renderer(command=FAKE_BROWSER, tmp_root=root, guard_factory=lambda: FakeGuard(echo.addr))
            own = quote("<script defer src='/static/js/main.js'></script>")  # the shell's tag survives in its DOM
            page = self.reader({"https://spa.test/": (200, HTML, SPA)}, renderer).read(
                f"https://spa.test/?mode=dump&inject={own}")
            self.assertIn("This text exists only after JavaScript ran", page.text)
            self.assertNotIn("ARGS", page.text)
            self.assertEqual(os.listdir(user_profile_root(root)), [])
            # a DOM that lost the shell's own tags is a different page: not used, and the failure is not cached
            other = self.reader({"https://spa.test/": (200, HTML, SPA)}, renderer).read("https://spa.test/?mode=dump")
            self.assertNotIn("This text exists only after JavaScript ran", other.text)
            self.assertTrue(any("failed (the rendered page no longer contains" in n for n in other.notes), other.notes)


if __name__ == "__main__":
    unittest.main()
