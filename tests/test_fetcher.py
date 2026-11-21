import gzip
import time
import unittest

from fresh_web.fetcher import FetchError, Fetcher, validate_url
from fresh_web.netguard import NetGuard
from fresh_web.ratelimit import HostRateLimiter

from .helpers import LocalServer, test_config


class PretendPublicGuard(NetGuard):
    """Treats the literal 127.0.0.1 test server as public so redirect hops can be tested offline."""

    def resolve(self, host, port):
        if host == "127.0.0.1":
            return NetGuard(True).resolve(host, port)
        return super().resolve(host, port)


def make_fetcher(**cfg):
    config = test_config(**cfg)
    return Fetcher(config, HostRateLimiter(0), PretendPublicGuard(False))


class ValidateUrlTests(unittest.TestCase):
    def test_rejects_bad_schemes_and_credentials(self):
        for url in ["file:///etc/passwd", "ftp://example.com/x", "gopher://x", "javascript:alert(1)",
                    "http://user:pass@example.com/", "", "http://", "http://[::1"]:
            with self.subTest(url=url):
                with self.assertRaises(FetchError):
                    validate_url(url)

    def test_accepts_http_https(self):
        self.assertEqual(validate_url("https://example.com/a?b=1")[2], 443)
        self.assertEqual(validate_url("http://example.com:8080/")[2], 8080)


class FetcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer().__enter__()
        s = cls.server
        s.add("/hello", body=b"<p>hello</p>", headers={"Content-Type": "text/html; charset=utf-8"})
        s.add("/gz", body=b"compressed text " * 100, headers={"Content-Type": "text/plain"}, gzip_body=True)
        s.add("/bomb", body=b"\0" * 5_000_000, headers={"Content-Type": "text/plain"}, gzip_body=True)
        s.add("/big", body=b"x" * 300_000, headers={"Content-Type": "text/plain"})
        s.add("/redirect", status=302, headers={"Location": "/hello"})
        s.add("/to-localhost", status=302, headers={"Location": f"http://localhost:{s.port}/hello"})
        s.add("/to-metadata", status=301, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        s.add("/to-ipv6", status=307, headers={"Location": f"http://[::1]:{s.port}/hello"})
        s.add("/to-decimal", status=302, headers={"Location": f"http://2130706433:{s.port}/hello"})
        s.add("/to-file", status=302, headers={"Location": "file:///etc/passwd"})
        s.add("/loop", status=302, headers={"Location": "/loop"})

        def slow(h):
            time.sleep(2.5)
            h.send_response(200)
            h.end_headers()
            h.wfile.write(b"late")

        s.add_handler("/slow", slow)

        def post_redirect(h):
            h.send_response(303)
            h.send_header("Location", "/method")
            h.send_header("Content-Length", "0")
            h.end_headers()

        def method(h):
            body = h.command.encode()
            h.send_response(200)
            h.send_header("Content-Length", str(len(body)))
            h.end_headers()
            h.wfile.write(body)

        s.add_handler("/post", post_redirect)
        s.add_handler("/method", method)

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def url(self, path):
        return self.server.base + path

    def test_basic_get(self):
        resp = make_fetcher().get(self.url("/hello"))
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, b"<p>hello</p>")
        self.assertEqual(resp.content_type, "text/html")
        self.assertEqual(resp.charset, "utf-8")

    def test_gzip_is_decoded(self):
        resp = make_fetcher().get(self.url("/gz"))
        self.assertEqual(resp.body, b"compressed text " * 100)

    def test_decompression_bomb_is_capped(self):
        resp = make_fetcher(max_bytes=100_000).get(self.url("/bomb"))
        self.assertTrue(resp.truncated)
        self.assertLessEqual(len(resp.body), 100_000)

    def test_size_cap(self):
        resp = make_fetcher(max_bytes=100_000).get(self.url("/big"))
        self.assertTrue(resp.truncated)
        self.assertEqual(len(resp.body), 100_000)

    def test_follows_relative_redirect(self):
        resp = make_fetcher().get(self.url("/redirect"))
        self.assertEqual(resp.final_url, self.url("/hello"))
        self.assertEqual(resp.redirects, [self.url("/hello")])

    def test_redirect_to_private_hosts_is_blocked_at_every_hop(self):
        for path in ["/to-localhost", "/to-metadata", "/to-ipv6", "/to-decimal"]:
            with self.subTest(path=path):
                with self.assertRaises(FetchError) as ctx:
                    make_fetcher().get(self.url(path))
                self.assertIn(ctx.exception.kind, ("blocked", "network"))

    def test_redirect_to_file_scheme_is_refused(self):
        with self.assertRaises(FetchError) as ctx:
            make_fetcher().get(self.url("/to-file"))
        self.assertEqual(ctx.exception.kind, "scheme")

    def test_redirect_loop(self):
        with self.assertRaises(FetchError) as ctx:
            make_fetcher().get(self.url("/loop"))
        self.assertEqual(ctx.exception.kind, "redirects")

    def test_timeout(self):
        start = time.monotonic()
        with self.assertRaises(FetchError) as ctx:
            make_fetcher().get(self.url("/slow"), timeout=1.0)
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertLess(time.monotonic() - start, 2.4)

    def test_303_turns_post_into_get(self):
        resp = make_fetcher().request(self.url("/post"), method="POST", data=b"a=1")
        self.assertEqual(resp.body, b"GET")

    def test_default_guard_blocks_loopback(self):
        fetcher = Fetcher(test_config(), HostRateLimiter(0))
        with self.assertRaises(FetchError) as ctx:
            fetcher.get(self.url("/hello"))
        self.assertEqual(ctx.exception.kind, "blocked")

    def test_allow_private_config(self):
        fetcher = Fetcher(test_config(allow_private=True), HostRateLimiter(0))
        self.assertEqual(fetcher.get(self.url("/hello")).status, 200)

    def test_robots_hook_can_refuse(self):
        fetcher = Fetcher(test_config(), HostRateLimiter(0), PretendPublicGuard(False),
                          robots_check=lambda url, wait: "robots.txt disallows")
        with self.assertRaises(FetchError) as ctx:
            fetcher.get(self.url("/hello"), check_robots=True)
        self.assertEqual(ctx.exception.kind, "robots")
        self.assertEqual(fetcher.get(self.url("/hello")).status, 200)  # not checked unless asked


class GzipHelperTests(unittest.TestCase):
    def test_truncated_gzip_stream_still_decodes_prefix(self):
        from fresh_web.fetcher import _decoder

        data = gzip.compress(b"abc" * 10000)[:200]
        out = _decoder("gzip").decompress(data, 1000)
        self.assertTrue(out.startswith(b"abc"))


if __name__ == "__main__":
    unittest.main()
