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
import unittest
from urllib.parse import quote

from fresh_web.cache import DiskCache
from fresh_web.config import Config
from fresh_web.guardproxy import GuardProxy
from fresh_web.netguard import NetGuard
from fresh_web.reader import Reader
from fresh_web.render import (RenderError, Rendered, Renderer, browser_args, browser_name, find_browser,
                              looks_js_rendered, sweep_stale_profiles)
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


# ---------------------------------------------------------------------------- proxy policy
PUBLIC = "93.184.216.34"


class FakeGuard(NetGuard):
    """The real NetGuard policy on a fake resolver; every allowed dial lands on a local server instead."""

    TABLE = {
        "public.test": [PUBLIC],
        "rebind.test": ["127.0.0.1"],
        "mixed.test": [PUBLIC, "10.0.0.1"],
        "meta.test": ["169.254.169.254"],
        "v6meta.test": ["::ffff:169.254.169.254"],
        "2130706433": ["127.0.0.1"],  # what an OS resolver makes of a numeric host
    }

    def __init__(self, upstream, allow_private=False):
        super().__init__(allow_private, resolver=self._fake_getaddrinfo)
        self.upstream = upstream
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
        return Renderer(tmp_root=self.root, **kw)

    def assert_no_profiles_left(self):
        self.assertEqual(os.listdir(self.root), [])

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
        self.assertEqual(os.path.dirname(profile), self.root)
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

    def test_browser_traffic_goes_through_the_guard_proxy(self):
        res = self.renderer().render("https://app.test/?mode=proxy&target=127.0.0.1:9", 20)
        self.assertIn("CONNECT status: HTTP/1.1 403", res.html)
        self.assertIn("GET status: HTTP/1.1 403", res.html)
        self.assertEqual(res.refused, 2)
        self.assertEqual(res.refused_targets, ["127.0.0.1:9", "127.0.0.1:9"])
        self.assert_no_profiles_left()

    def test_timeout_kills_the_whole_process_tree(self):
        pidfile = os.path.join(self.root, "pids.txt")
        started = time.monotonic()
        with self.assertRaises(RenderError) as ctx:
            self.renderer().render(f"https://app.test/?mode=hang&pidfile={quote(pidfile)}", 4)
        elapsed = time.monotonic() - started
        self.assertIn("did not finish", str(ctx.exception))
        self.assertLess(elapsed, 20)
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
        old = os.path.join(self.root, "fresh-web-browser-old")
        new = os.path.join(self.root, "fresh-web-browser-new")
        other = os.path.join(self.root, "unrelated")
        for d in (old, new, other):
            os.makedirs(os.path.join(d, "Default"))
        past = time.time() - 7200
        os.utime(old, (past, past))
        self.assertEqual(sweep_stale_profiles(self.root), 1)
        self.assertEqual(sorted(os.listdir(self.root)), ["fresh-web-browser-new", "unrelated"])


# ---------------------------------------------------------------------------- reader wiring
SPA = shell('<noscript>You need to enable JavaScript to run this app.</noscript><div id="root"></div>',
            '<script defer src="/static/js/main.js"></script>').encode()
NORMAL = shell(f"<article><h1>Normal page</h1>{ARTICLE}</article><script src='/static/js/main.js'></script>").encode()
HTML = {"Content-Type": "text/html; charset=utf-8"}


class FakeRenderer:
    def __init__(self, html="", error=None, available=True, refused=0):
        self.html, self.error, self._available, self.refused = html, error, available, refused
        self.calls = []

    def available(self):
        return self._available

    def render(self, url, timeout):
        self.calls.append((url, timeout))
        if self.error:
            raise RenderError(self.error)
        return Rendered(self.html, "Chrome", self.refused, False)


class ReaderWiringTests(unittest.TestCase):
    def reader(self, routes, renderer):
        return Reader(test_config(), FakeFetcher(routes), DiskCache(None, enabled=False), renderer)

    def test_app_shell_is_rendered(self):
        fake = FakeRenderer(shell(f"<main><h1>Dashboard</h1>{ARTICLE}</main>"), refused=3)
        page = self.reader({"https://spa.test/": (200, HTML, SPA)}, fake).read("https://spa.test/")
        self.assertEqual(fake.calls, [("https://spa.test/", 5.0)])
        self.assertIn("A genuine paragraph", page.text)
        self.assertEqual(page.title, "App")
        self.assertTrue(any("headless Chrome" in n and "3 request(s)" in n for n in page.notes), page.notes)
        self.assertFalse(any("may be incomplete" in n for n in page.notes), page.notes)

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
            renderer = Renderer(command=FAKE_BROWSER, tmp_root=root)
            page = self.reader({"https://spa.test/": (200, HTML, SPA)}, renderer).read("https://spa.test/?mode=dump")
            self.assertIn("This text exists only after JavaScript ran", page.text)
            self.assertNotIn("ARGS", page.text)
            self.assertEqual(os.listdir(root), [])


if __name__ == "__main__":
    unittest.main()
