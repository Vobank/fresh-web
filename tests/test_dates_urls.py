import unittest
from datetime import datetime, timedelta, timezone

from fresh_web.dates import age, find_date_in_text, iso, parse_date
from fresh_web.urls import absolutize, canonical, host_of, is_http_url

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)


class DateTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "2026-11-20T03:15:00Z": "2026-11-20T03:15:00+00:00",
            "2026-11-19T22:15:00-05:00": "2026-11-20T03:15:00+00:00",
            "2026-11-20T03:15:00.123456+0000": "2026-11-20T03:15:00+00:00",
            "2026-11-20 03:15": "2026-11-20T03:15:00+00:00",
            "2026-11-20": "2026-11-20T00:00:00+00:00",
            "20261120T031500Z": "2026-11-20T03:15:00+00:00",
            "Fri, 20 Nov 2026 14:36:47 GMT": "2026-11-20T14:36:47+00:00",
            "Tue, 17 Nov 2026 10:00:00 +0000": "2026-11-17T10:00:00+00:00",
            "November 3, 2026": "2026-11-03T00:00:00+00:00",
            "Nov. 3rd, 2026": "2026-11-03T00:00:00+00:00",
            "3 November 2026": "2026-11-03T00:00:00+00:00",
            "2026/11/03": "2026-11-03T00:00:00+00:00",
            "1795195840": "2026-11-20T17:30:40+00:00",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_date(raw, NOW).isoformat(), expected)

    def test_rejects_garbage_and_implausible(self):
        for raw in ["", "yesterday", "bad", "2026-13-40", "1850-01-01", "2030-01-01", None, [], "9" * 200, True]:
            with self.subTest(raw=raw):
                self.assertIsNone(parse_date(raw, NOW))

    def test_iso_and_age(self):
        self.assertEqual(iso(datetime(2026, 11, 20, tzinfo=timezone.utc)), "2026-11-20")
        self.assertEqual(iso(datetime(2026, 11, 20, 5, 7, tzinfo=timezone.utc)), "2026-11-20T05:07Z")
        self.assertEqual(age(NOW - timedelta(minutes=5), NOW), "5m ago")
        self.assertEqual(age(NOW - timedelta(hours=3), NOW), "3h ago")
        self.assertEqual(age(NOW - timedelta(days=2), NOW), "2d ago")
        self.assertEqual(age(NOW - timedelta(days=100), NOW), "3mo ago")
        self.assertEqual(age(NOW - timedelta(days=3650), NOW), "10y ago")

    def test_find_date_in_snippet(self):
        self.assertEqual(find_date_in_text("Nov 19, 2026 · Python 3.11 introduced", NOW).day, 19)
        self.assertIsNone(find_date_in_text("No date here at all", NOW))


class UrlTests(unittest.TestCase):
    def test_canonical_dedupes_trivial_variants(self):
        a = canonical("https://www.Example.com/path/?utm_source=x&b=2&a=1#frag")
        b = canonical("http://example.com/path?a=1&b=2&fbclid=zzz")
        self.assertEqual(a, b)
        self.assertEqual(canonical("https://example.com/index.html"), canonical("https://example.com/"))
        self.assertNotEqual(canonical("https://example.com/a?id=1"), canonical("https://example.com/a?id=2"))

    def test_absolutize(self):
        base = "https://example.com/docs/page.html"
        self.assertEqual(absolutize(base, "../x"), "https://example.com/x")
        self.assertEqual(absolutize(base, "//cdn.example.com/y"), "https://cdn.example.com/y")
        self.assertIsNone(absolutize(base, "javascript:alert(1)"))
        self.assertIsNone(absolutize(base, " JavaScript:alert(1)"))
        self.assertIsNone(absolutize(base, "#top"))
        self.assertIsNone(absolutize(base, "data:text/html,x"))
        self.assertEqual(absolutize(base, "mailto:a@b.c"), "mailto:a@b.c")

    def test_helpers(self):
        self.assertEqual(host_of("https://www.example.com:8080/x"), "example.com")
        self.assertTrue(is_http_url("http://a.b"))
        self.assertFalse(is_http_url("ftp://a.b"))
        self.assertFalse(is_http_url("http://[::1"))


if __name__ == "__main__":
    unittest.main()
