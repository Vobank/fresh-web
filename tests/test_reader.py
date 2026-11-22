import codecs
import json
import time
import unittest
import zlib

from fresh_web.cache import DiskCache
from fresh_web.fetcher import FetchError
from fresh_web.pdf import extract_pdf_text
from fresh_web.reader import Reader, decode_body

from .helpers import FakeFetcher, fixture_bytes, test_config, temp_dir


def make_pdf(lines, compress=True):
    content = b"BT /F1 12 Tf 72 720 Td " + b" ".join(
        b"(" + line.replace(b"(", b"\\(").replace(b")", b"\\)") + b") Tj 0 -14 Td" for line in lines
    ) + b" ET"
    stream = zlib.compress(content) if compress else content
    filt = b"/Filter /FlateDecode " if compress else b""
    return (
        b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
        b"4 0 obj << " + filt + b"/Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream +
        b"\nendstream endobj\ntrailer << /Root 1 0 R >>\n%%EOF"
    )


class DecodeTests(unittest.TestCase):
    def test_priority_order(self):
        self.assertEqual(decode_body("café".encode("utf-8"), None), "café")
        self.assertEqual(decode_body("café".encode("cp1252"), None), "café")  # utf-8 fails -> cp1252
        self.assertEqual(decode_body("café".encode("cp1252"), "iso-8859-1"), "café")
        self.assertEqual(decode_body(b'<meta charset="koi8-r">' + "мир".encode("koi8-r"), None)[-3:], "мир")
        self.assertEqual(decode_body(b"\xef\xbb\xbfhi", "latin-1"), "hi")
        self.assertEqual(decode_body(b"\xff\xfeh\x00i\x00", None), "hi")
        self.assertEqual(decode_body("ok".encode(), "no-such-charset"), "ok")
        self.assertEqual(decode_body('<?xml version="1.0" encoding="windows-1251"?>'.encode() + "Да".encode("cp1251"), None)[-2:], "Да")

    def test_utf16_labels_without_a_bom(self):
        page = '<html><head><meta charset="utf-16"></head><body><p>héllo wörld</p></body></html>'.encode("utf-8")
        page += b" " * (len(page) % 2)
        self.assertIn("héllo wörld", decode_body(page, None))  # WHATWG: meta utf-16 means utf-8
        xml = '<?xml version="1.0" encoding="UTF-16"?><rss>ünï</rss>'.encode("utf-8")
        self.assertIn("ünï", decode_body(xml, None))
        self.assertEqual(decode_body(b"<html><body>hi there</body></html>", "utf-16"),
                         "<html><body>hi there</body></html>")  # no NUL byte: the label is wrong
        real = "<p>hi</p>".encode("utf-16-le")
        self.assertEqual(decode_body(real, "utf-16le"), "<p>hi</p>")  # a real UTF-16 body still decodes
        self.assertEqual(decode_body(codecs.BOM_UTF16_BE + "<p>ok</p>".encode("utf-16-be"), None), "<p>ok</p>")

    def test_wrong_header_charset_falls_back(self):
        # Header claims UTF-8 but bytes are cp1252: strict decode fails, meta/utf-8 fail, replacement used.
        out = decode_body("naïve".encode("cp1252"), "utf-8")
        self.assertTrue(out.startswith("na"))


class ReaderTests(unittest.TestCase):
    def reader(self, routes, **cfg):
        return Reader(test_config(**cfg), FakeFetcher(routes), DiskCache(None, enabled=False))

    def test_html_page(self):
        r = self.reader({"https://n.test/a": (200, {"Content-Type": "text/html; charset=utf-8"}, fixture_bytes("article_news.html"))})
        page = r.read("https://n.test/a")
        self.assertEqual(page.kind, "html")
        self.assertIn("riverfront", page.text)
        self.assertEqual(page.author, "Dana Rivera, Sam Okafor")
        self.assertTrue(page.published.startswith("2026-11-20T03:15"))

    def test_http_last_modified_is_not_the_article_date(self):
        from datetime import datetime, timezone

        from fresh_web.tools import format_page

        body = b"<html><head><title>Old story</title></head><body><article><p>" + b"An old article. " * 40 + b"</p></article></body></html>"
        fresh = {"Content-Type": "text/html", "Last-Modified": "Sat, 21 Nov 2026 08:00:00 GMT"}
        r = self.reader({
            "https://news.test/2014/03/12/old-story": (200, fresh, body),
            "https://news.test/undated": (200, fresh, body),
        })
        now = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)

        dated = r.read("https://news.test/2014/03/12/old-story")
        self.assertEqual(dated.modified, "")
        self.assertTrue(dated.published.startswith("2014-03-12"), dated.published)
        out = format_page(dated, 0, 5000, now=now)
        self.assertNotIn("Modified: 2026-11-21", out)
        self.assertIn("Published: 2014-03-12", out)

        undated = r.read("https://news.test/undated")
        self.assertEqual((undated.published, undated.modified), ("", ""))
        out = format_page(undated, 0, 5000, now=now)
        self.assertIn("Date: unknown", out)
        self.assertIn("server Last-Modified: 2026-11-21T08:00Z", out)
        self.assertNotIn("Modified: 2026-11-21T08:00Z (4h ago)\n", out)

    def test_deeply_nested_json_falls_back_to_text(self):
        deep = b"[" * 100000 + b"]" * 100000
        html = (b"<html><head><script type=\"application/ld+json\">" + deep + b"</script></head><body><article><p>"
                + b"Readable article text. " * 20 + b"</p></article></body></html>")
        r = self.reader({
            "https://j.test/deep.json": (200, {"Content-Type": "application/json"}, deep),
            "https://j.test/page": (200, {"Content-Type": "text/html"}, html),
        })
        page = r.read("https://j.test/deep.json")
        self.assertEqual(page.kind, "json")
        self.assertTrue(page.text.startswith("[[[["))
        self.assertTrue(any("nested" in n for n in page.notes), page.notes)
        self.assertIn("Readable article text.", r.read("https://j.test/page").text)

    def test_legacy_charset_from_meta(self):
        r = self.reader({"http://bob.test/": (200, {"Content-Type": "text/html"}, fixture_bytes("messy_legacy.html"))})
        page = r.read("http://bob.test/")
        self.assertIn("30 µF", page.text)

    def test_json_feed_text_binary(self):
        r = self.reader({
            "https://j.test/": (200, {"Content-Type": "application/json"}, b'{"b": [1, 2], "a": "\\u00e9"}'),
            "https://f.test/": (200, {"Content-Type": "application/atom+xml"}, fixture_bytes("feed_atom.xml")),
            "https://t.test/": (200, {"Content-Type": "text/plain"}, b"line one\nline two"),
            "https://b.test/": (200, {"Content-Type": "image/png"}, b"\x89PNG\r\n\x1a\n" + b"\x00" * 100),
            "https://x.test/": (200, {}, b"<?xml version='1.0'?><rss version='2.0'><channel><item><title>T</title><link>https://l.test/</link></item></channel></rss>"),
        })
        page = r.read("https://j.test/")
        self.assertEqual(page.kind, "json")
        self.assertEqual(json.loads(page.text), {"b": [1, 2], "a": "é"})
        page = r.read("https://f.test/")
        self.assertEqual(page.kind, "feed")
        self.assertIn("1. Shipping v2 of our parser · 2026-11-18T12:00Z", page.text)
        self.assertEqual(page.title, "Example Engineering Blog")
        self.assertEqual(r.read("https://t.test/").text, "line one\nline two")
        page = r.read("https://b.test/")
        self.assertEqual(page.kind, "binary")
        self.assertIn("not readable as text", page.notes[-1])
        self.assertEqual(r.read("https://x.test/").kind, "feed")

    def test_http_errors_and_challenges(self):
        r = self.reader({
            "https://e.test/403": (403, {"Content-Type": "text/html"}, b"<title>Just a moment...</title>"),
            "https://e.test/429": (429, {}, b""),
            "https://e.test/404": (404, {"Content-Type": "text/html"}, b"<p>nope</p>"),
        })
        with self.assertRaises(FetchError) as ctx:
            r.read("https://e.test/403")
        self.assertIn("bot challenge", str(ctx.exception))
        with self.assertRaises(FetchError) as ctx:
            r.read("https://e.test/429")
        self.assertIn("rate limited", str(ctx.exception))
        with self.assertRaises(FetchError) as ctx:
            r.read("https://e.test/404")
        self.assertEqual(ctx.exception.status, 404)

    def test_js_only_page_note(self):
        html = b"<html><head><script src=a.js></script><script src=b.js></script><script>x</script></head><body><div id=\"root\"></div></body></html>"
        r = self.reader({"https://spa.test/": (200, {"Content-Type": "text/html"}, html)})
        page = r.read("https://spa.test/")
        self.assertTrue(any("JavaScript" in n for n in page.notes))

    def test_google_news_links_explained(self):
        r = self.reader({})
        with self.assertRaises(FetchError) as ctx:
            r.read("https://news.google.com/rss/articles/CBMiXYZ?oc=5")
        self.assertEqual(ctx.exception.kind, "unsupported")

    def test_pdf(self):
        pdf = make_pdf([b"Quarterly report (draft)", b"Revenue grew 12 percent year over year.", b"Costs were flat."])
        r = self.reader({"https://p.test/r.pdf": (200, {"Content-Type": "application/pdf"}, pdf)})
        page = r.read("https://p.test/r.pdf")
        self.assertEqual(page.kind, "pdf")
        self.assertIn("Quarterly report (draft)", page.text)
        self.assertIn("Revenue grew 12 percent", page.text)

    def test_cache_roundtrip(self):
        with temp_dir() as d:
            from pathlib import Path

            fetcher = FakeFetcher({"https://c.test/": (200, {"Content-Type": "text/plain"}, b"cached body text")})
            reader = Reader(test_config(cache_enabled=True), fetcher, DiskCache(Path(d)))
            first = reader.read("https://c.test/")
            second = reader.read("https://c.test/")
            self.assertEqual(first.text, second.text)
            self.assertEqual(len(fetcher.calls), 1)
            self.assertIn("served from cache", second.notes)


class PdfTests(unittest.TestCase):
    def test_uncompressed_and_tj_arrays(self):
        content = b"BT [(Hel) 20 (lo) -300 (World)] TJ ET"
        pdf = b"%PDF-1.4\n4 0 obj << /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream endobj"
        pdf = pdf + b"\n" + make_pdf([b"Second stream has more readable words in it."], compress=False)[8:]
        text = extract_pdf_text(pdf)
        self.assertIn("Hello World", text)

    def test_unreadable_returns_none(self):
        self.assertIsNone(extract_pdf_text(b"not a pdf"))
        self.assertIsNone(extract_pdf_text(b"%PDF-1.7\n" + bytes(range(256)) * 10))
        garbage = make_pdf([bytes([0x01, 0x02, 0x03, 0x04]) * 20])
        self.assertIsNone(extract_pdf_text(garbage))
        self.assertIsNone(extract_pdf_text(make_pdf([b"encrypted"]) + b"/Encrypt 5 0 R"))

    def test_hostile_pdfs_parse_quickly(self):
        five_mb = 5_000_000
        cases = {
            "dict openers": b"%PDF-1.4\n" + b"<<" * (five_mb // 2),
            "stream keywords": b"%PDF-1.4\n" + b"<< >>stream\n" * (five_mb // 12) + b"endstream",
            "many tiny streams": b"%PDF-1.4\n" + b"1 0 obj << >>\nstream\nBT (x) Tj ET\nendstream endobj\n" * 60000,
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                started = time.monotonic()
                extract_pdf_text(data)
                self.assertLess(time.monotonic() - started, 1.0)

    def test_hostile_content_stream_is_cut_by_the_time_budget(self):
        from fresh_web import pdf

        data = b"%PDF-1.4\n1 0 obj << >>\nstream\nBT " + b"(a(b" * 1_250_000 + b"\nendstream"
        started = time.monotonic()
        extract_pdf_text(data)
        self.assertLess(time.monotonic() - started, getattr(pdf, "_TIME_BUDGET", 0.0) + 0.5)

    def test_streams_after_a_hostile_prefix_still_found(self):
        words = b"Readable words that come after a large amount of junk."
        pdf = b"%PDF-1.4\n" + b"<<" * 50000 + b"\n" + make_pdf([words], compress=True)[8:]
        self.assertIn(words.decode(), extract_pdf_text(pdf) or "")


if __name__ == "__main__":
    unittest.main()
