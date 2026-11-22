import codecs
import json
import time
import unittest
import zlib

from fresh_web.cache import DiskCache
from fresh_web.fetcher import FetchError
from fresh_web.pdf import extract_pdf, extract_pdf_text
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


def build_pdf(objects, trailer=b"/Root 1 0 R", compress=True):
    """objects: (number, dictionary or other value, stream content or None), written in the given order."""
    out = b"%PDF-1.5\n"
    for num, value, stream in objects:
        if stream is None:
            out += b"%d 0 obj\n%s\nendobj\n" % (num, value)
            continue
        data = zlib.compress(stream) if compress else stream
        filt = b"/Filter /FlateDecode " if compress else b""
        out += b"%d 0 obj\n<< %s/Length %d >>\nstream\n%s\nendstream\nendobj\n" % (num, filt, len(data), data)
    return out + b"trailer\n<< " + trailer + b" >>\n%%EOF\n"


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

    def test_feed_channel_title_is_unescaped(self):
        feed = (b'<?xml version="1.0"?><rss version="2.0"><channel><title>Tom &amp;amp; Jerry&amp;#39;s &lt;b&gt;News&lt;/b&gt;'
                b'</title><item><title>A &amp; B</title><link>https://e.test/1</link></item></channel></rss>')
        cdata = b'<rss version="2.0"><channel><title><![CDATA[Caf&eacute; <i>blog</i>]]></title><item><title>T</title></item></channel></rss>'
        r = self.reader({"https://f.test/a": (200, {"Content-Type": "application/rss+xml"}, feed),
                         "https://f.test/b": (200, {"Content-Type": "application/rss+xml"}, cdata)})
        self.assertEqual(r.read("https://f.test/a").title, "Tom & Jerry's News")
        self.assertEqual(r.read("https://f.test/b").title, "Café blog")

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
        content = b"BT [(Hel) 20 (lo) -300 (World)] TJ ET BT (Second stream has more readable words in it.) Tj ET"
        pdf = build_pdf([(1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
                         (3, b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>", None), (4, b"", content)], compress=False)
        text = extract_pdf_text(pdf)
        self.assertIn("Hello World", text)

    def test_text_follows_the_page_tree_not_the_file_order(self):
        # Page 3's content comes first in the file, page 1's last; one page has a /Contents array behind an
        # indirect reference and the tree has a nested /Pages node and a cycle.
        pdf = build_pdf([
            (9, b"", b"BT (Third page: the conclusion and the references of the paper.) Tj ET"),
            (8, b"", b"BT (Second page, part two: more of the method.) Tj ET"),
            (7, b"", b"BT (Second page, part one: the method section.) Tj ET"),
            (6, b"[7 0 R 8 0 R]", None),
            (5, b"", b"BT (First page: Attention Is All You Need. Abstract.) Tj ET"),
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None),
            (2, b"<< /Type /Pages /Kids [3 0 R 10 0 R] /Count 3 >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 20 0 R >> >> /Contents 5 0 R >>", None),
            (10, b"<< /Type /Pages /Parent 2 0 R /Kids [11 0 R 12 0 R 2 0 R] >>", None),
            (11, b"<< /Type /Page /Parent 10 0 R /Contents 6 0 R >>", None),
            (12, b"<< /Type /Page /Parent 10 0 R /Contents [9 0 R] >>", None),
            (13, b"<< /Title (Attention Is All You Need) /CreationDate (D:20170612001231+02'00') >>", None),
        ], trailer=b"/Root 1 0 R /Info 13 0 R")
        result = extract_pdf(pdf)
        lines = [line for line in result.text.splitlines() if line]
        self.assertTrue(lines[0].startswith("First page"), lines)
        self.assertEqual([line.split(":")[0] for line in lines],
                         ["First page", "Second page, part one", "Second page, part two", "Third page"])
        self.assertTrue(result.page_order)
        self.assertEqual(result.title, "Attention Is All You Need")
        self.assertEqual(result.created, "2017-06-12T00:12:31+02:00")

    def test_page_tree_inside_an_object_stream(self):
        packed = [(1, b"<< /Type /Catalog /Pages 2 0 R >>"), (2, b"<< /Type /Pages /Kids [4 0 R 3 0 R] >>"),
                  (3, b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>"), (4, b"<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>")]
        offsets, body = [], b""
        for num, obj in packed:
            offsets.append(b"%d %d" % (num, len(body)))
            body += obj + b"\n"
        index = b" ".join(offsets) + b"\n"
        objstm = (b"<< /Type /ObjStm /N 4 /First " + str(len(index)).encode() + b" /Filter /FlateDecode /Length %d >>")
        data = zlib.compress(index + body)
        pdf = (b"%PDF-1.5\n5 0 obj\n<< /Length 60 >>\nstream\nBT (This sentence belongs on the second page.) Tj ET\nendstream\nendobj\n"
               b"6 0 obj\n<< /Length 60 >>\nstream\nBT (This sentence belongs on the first page.) Tj ET\nendstream\nendobj\n"
               b"7 0 obj\n" + objstm % len(data) + b"\nstream\n" + data + b"\nendstream\nendobj\n"
               b"8 0 obj\n<< /Type /XRef /Root 1 0 R /Length 0 >>\nstream\n\nendstream\nendobj\n%%EOF")
        result = extract_pdf(pdf)
        self.assertEqual(result.text.splitlines(), ["This sentence belongs on the first page.", "This sentence belongs on the second page."])
        self.assertTrue(result.page_order)

    def test_without_a_page_tree_file_order_is_kept_and_flagged(self):
        pdf = build_pdf([(5, b"", b"BT (Some readable text in the first stream here.) Tj ET"),
                         (6, b"", b"BT (And more readable text in the second stream.) Tj ET")], trailer=b"")
        result = extract_pdf(pdf)
        self.assertTrue(result.text.startswith("Some readable text"))
        self.assertFalse(result.page_order)
        r = Reader(test_config(), FakeFetcher({"https://p.test/files/Paper%20v2.pdf?download=1": (200, {"Content-Type": "application/pdf"}, pdf)}),
                   DiskCache(None, enabled=False))
        page = r.read("https://p.test/files/Paper%20v2.pdf?download=1")
        self.assertEqual(page.title, "Paper v2.pdf")  # no /Info title: the file name, without the query string
        self.assertTrue(any("file order" in n for n in page.notes), page.notes)

    def test_reader_uses_pdf_info(self):
        pdf = build_pdf([(1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
                         (3, b"<< /Type /Page /Contents 4 0 R >>", None),
                         (4, b"", b"BT (A readable sentence about the annual report.) Tj ET"),
                         (5, b"<< /Title <FEFF0041006E006E00750061006C> /CreationDate (D:20260301) /ModDate (D:20260302103000Z) >>", None)],
                        trailer=b"/Root 1 0 R /Info 5 0 R")
        r = Reader(test_config(), FakeFetcher({"https://p.test/r.pdf?x=1": (200, {"Content-Type": "application/pdf"}, pdf)}),
                   DiskCache(None, enabled=False))
        page = r.read("https://p.test/r.pdf?x=1")
        self.assertEqual(page.title, "Annual")
        self.assertEqual(page.published, "2026-03-01T00:00:00+00:00")
        self.assertEqual(page.modified, "2026-03-02T10:30:00+00:00")
        self.assertFalse(any("file order" in n for n in page.notes))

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
            "wide cyclic page tree": b"%PDF-1.5\n1 0 obj << /Pages 2 0 R >> endobj\n" + b"\n".join(
                b"%d 0 obj << /Type /Pages /Kids [%s] >> endobj" % (i, b" ".join(b"%d 0 R" % k for k in range(2, 10002)))
                for i in range(2, 42)) + b"\n" + b"9 0 obj [" * 100000 + b"\ntrailer << /Root 1 0 R >>",
        }
        # Font encodings: 300 fonts with 50 distinct ToUnicode CMaps full of unterminated sections and wide
        # ranges, an /Encoding with thousands of unterminated /Differences arrays; the same without a page tree.
        cmap = zlib.compress(b"begincmap beginbfrange " + b"<00> <FF> <0041>\n" * 15000 + b"endbfrange "
                             + b"beginbfchar " * 20000)
        fonts = b"".join(b"%d 0 obj << /Type /Font /ToUnicode %d 0 R /Encoding 9 0 R >> endobj\n" % (10 + i, 1000 + i % 50)
                         for i in range(300))
        cmaps = b"".join(b"%d 0 obj << /Filter /FlateDecode /Length %d >>\nstream\n%s\nendstream endobj\n" % (1000 + j, len(cmap), cmap)
                         for j in range(50))
        diffs = b"9 0 obj << /Differences [" + b"/Differences [ 2 /fi " * 20000 + b">> endobj\n"
        page = (b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n2 0 obj << /Type /Pages /Kids [3 0 R] >> endobj\n"
                b"3 0 obj << /Type /Page /Resources << /Font << " + b" ".join(b"/F%d %d 0 R" % (i, 10 + i) for i in range(300))
                + b" >> >> /Contents 4 0 R >> endobj\n4 0 obj << /Length 40 >>\nstream\nBT /F1 1 Tf (some text here) Tj ET\nendstream endobj\n")
        cases["font encodings"] = b"%PDF-1.4\n" + page + fonts + cmaps + diffs + b"trailer << /Root 1 0 R >>"
        cases["Differences without a page tree"] = (b"%PDF-1.4\n" + b"/Differences [ 65 /A ] " * 200000 + b"/Differences [ 2 /fi " * 100000
                                                    + b"\n4 0 obj << /Length 40 >>\nstream\nBT (some text here) Tj ET\nendstream endobj\n")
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

    def test_object_stream_index_cannot_multiply_memory(self):
        # Every index entry points at the same 256 KiB region of a 512 KiB stream: copying each entry
        # up front made a 34 KB file allocate gigabytes. Entries are now sliced lazily and capped.
        import tracemalloc

        pairs = 20000
        header = b" ".join(b"%d 0 %d 262144" % (2 * i + 10, 2 * i + 11) for i in range(pairs)) + b" "
        comp = zlib.compress(header + b" " * 262144 * 2, 9)
        pdf = (b"%PDF-1.7\n1 0 obj\n<< /Type /ObjStm /N " + str(pairs * 2).encode() + b" /First " + str(len(header)).encode()
               + b" /Filter /FlateDecode /Length " + str(len(comp)).encode() + b" >>\nstream\n" + comp
               + b"\nendstream\nendobj\ntrailer << /Root 3 0 R >>\n%%EOF\n")
        self.assertLess(len(pdf), 200_000)
        tracemalloc.start()
        started = time.monotonic()
        try:
            extract_pdf(pdf)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 64_000_000)  # was about 5 GB for this file
        self.assertLess(time.monotonic() - started, 3.0)

    def test_object_stream_entries_are_capped_by_n(self):
        from fresh_web.pdf import _Objects, _Stream

        index = b"1 0 2 4 3 8 "
        raw = index + b"<<a>>" * 3
        data = b"%PDF-1.5\n7 0 obj\n<< /Type /ObjStm /N 2 /First " + str(len(index)).encode() + b" >>\nstream\n"
        start = len(data)
        data += raw + b"\nendstream\nendobj\n"
        objs = _Objects(data, [_Stream(start, start + len(raw), data[16:start - 8], 7)], time.monotonic() + 5)
        self.assertEqual(sorted(objs.packed), [1, 2])  # /N 2: the third entry is not indexed
        self.assertEqual(objs.body(1), b"<<a>")

    def test_tex_ligatures_from_font_encodings(self):
        # pdfTeX's Times (ptmr8r) puts fi/fl at codes 2/3 and Ł at 6 via /Encoding /Differences; a math font
        # on the same page uses code 2 for something else; a third font only has a /ToUnicode CMap.
        cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n1 begincodespacerange <00> <FF> endcodespacerange\n"
                b"2 beginbfchar\n<0B> <FB00>\n<11> <0131>\nendbfchar\n1 beginbfrange\n<93> <94> <201C>\nendbfrange\nendcmap")
        content = (b"BT /F1 10 Tf 72 720 Td (The model requires signi\\002cantly fewer \\003oating) Tj 0 -12 Td "
                   b"[(point ops and was the \\002rst of its kind, by \\006ukasz and the ) -250 (\\003ow team.)] TJ ET "
                   b"BT /F2 10 Tf 72 690 Td (a\\002b) Tj ET q BT /F3 10 Tf 72 670 Td <0B65637420939394> Tj ET Q "
                   b"BT 72 650 Td (\\002ne) Tj ET")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None),
            (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 /Resources << /Font << /F1 10 0 R /F2 11 0 R /F3 12 0 R >> >> >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>", None),  # resources inherited from the /Pages node
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /Type1 /BaseFont /AECCXO+NimbusRomNo9L-Regu /Encoding 13 0 R >>", None),
            (11, b"<< /Type /Font /Subtype /Type1 /BaseFont /HPHIWG+CMSY7 >>", None),
            (12, b"<< /Type /Font /Subtype /Type1 /BaseFont /X+CMR10 /ToUnicode 14 0 R >>", None),
            (13, b"<< /Type /Encoding /Differences [ 2 /fi /fl 6 /Lslash 34 /quotedbl 39 /quoteright ] >>", None),
            (14, b"", cmap),
        ]
        text = extract_pdf(build_pdf(objects)).text
        self.assertIn("The model requires significantly fewer floating", text)
        self.assertIn("point ops and was the first of its kind, by Łukasz and the flow team.", text)
        self.assertIn("a\x02b", text)  # the math font's code 2 is not "fi"
        self.assertIn("ffect ““”", text)  # ﬀ from the CMap is plain "ff"; the Q after it ends font F3
        self.assertIn("\x02ne", text.splitlines()[-1])  # restored by Q: no font set
        # Without a page tree (file order) the mappings all fonts agree on still apply.
        no_tree = build_pdf([(4, b"", content), (13, b"<< /Type /Encoding /Differences [ 2 /fi /fl 6 /Lslash ] >>", None)],
                            trailer=b"")
        result = extract_pdf(no_tree)
        self.assertIn("significantly fewer floating", result.text)
        self.assertIn("Łukasz", result.text)

    def test_title_from_the_first_page_when_info_has_none(self):
        body = b"The dominant sequence transduction models are based on complex recurrent networks. " * 3
        page1 = (b"BT /F1 8 Tf 72 760 Td (Provided proper attribution is provided, permission is granted.) Tj ET "
                 b"BT /F1 17.2 Tf 1 0 0 1 150 700 Tm (Attention Is All) Tj 0 -20 Td (You Need) Tj ET "
                 b"BT /F1 10 Tf 72 640 Td (Ashish Vaswani, Google Brain) Tj 0 -12 Td (" + body + b") Tj ET "
                 b"BT /F1 20 Tf 0 1 -1 0 30 200 Tm (arXiv:1706.03762v7 [cs.CL] 2 Aug 2023) Tj ET")
        page2 = b"BT /F1 24 Tf 72 700 Td (A huge heading on page two) Tj /F1 10 Tf 0 -20 Td (" + body + b") Tj ET"
        objects = [(1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R 5 0 R] >>", None),
                   (3, b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>", None), (4, b"", page1),
                   (5, b"<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>", None), (6, b"", page2)]
        pdf = build_pdf(objects)
        self.assertEqual(extract_pdf(pdf).title, "Attention Is All You Need")
        r = Reader(test_config(), FakeFetcher({"https://arxiv.test/pdf/1706.03762": (200, {"Content-Type": "application/pdf"}, pdf)}),
                   DiskCache(None, enabled=False))
        self.assertEqual(r.read("https://arxiv.test/pdf/1706.03762").title, "Attention Is All You Need")
        # One font size throughout: nothing stands out, so the file name stays the title.
        plain = build_pdf(objects[:3] + [(4, b"", b"BT /F1 10 Tf 72 700 Td (" + body + b") Tj ET")])
        self.assertEqual(extract_pdf(plain).title, "")
        # A title-sized line longer than 200 characters is not a title either.
        long_title = build_pdf(objects[:3] + [(4, b"", b"BT /F1 18 Tf 72 700 Td (" + body + b") Tj /F1 10 Tf 0 -20 Td ("
                                                    + body * 2 + b") Tj ET")])
        self.assertEqual(extract_pdf(long_title).title, "")

    def test_win_ansi_and_mac_roman_encodings(self):
        # The IRS W-4 sets "Employee’s" and "Steps 2–4" in WinAnsiEncoding fonts: as Latin-1, 0x92 and 0x96
        # are C1 control characters that the cleanup strips ("Employees", "Steps 24").
        content = (b"BT /F1 10 Tf 72 720 Td (Employee\\222s Withholding Certificate, Steps 2\\2264 \\223if any\\224) Tj ET "
                   b"BT /F2 10 Tf 72 700 Td (Mac Roman: it\\325s 1\\3203 pages, caf\\216 \\245 done) Tj ET "
                   b"BT /F3 10 Tf 72 680 Td (Base encoding plus differences: \\325 and \\002rst) Tj ET "
                   b"BT /F4 10 Tf 72 660 Td (No encoding named \\205 still WinAnsi\\222s quotes) Tj ET")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 10 0 R /F2 11 0 R /F3 12 0 R /F4 13 0 R >> >>"
                b" /Contents 4 0 R >>", None),
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /TrueType /BaseFont /HelveticaNeue /Encoding /WinAnsiEncoding >>", None),
            (11, b"<< /Type /Font /Subtype /Type1 /BaseFont /Times /Encoding /MacRomanEncoding >>", None),
            (12, b"<< /Type /Font /Subtype /Type1 /BaseFont /X /Encoding << /BaseEncoding /MacRomanEncoding"
                 b" /Differences [ 2 /fi ] >> >>", None),
            (13, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", None),
        ]
        r = Reader(test_config(), FakeFetcher({"https://p.test/fw4.pdf": (200, {"Content-Type": "application/pdf"}, build_pdf(objects))}),
                   DiskCache(None, enabled=False))
        text = r.read("https://p.test/fw4.pdf").text
        self.assertIn("Employee’s Withholding Certificate, Steps 2–4 “if any”", text)
        self.assertIn("Mac Roman: it’s 1–3 pages, café • done", text)
        self.assertIn("Base encoding plus differences: ’ and first", text)
        self.assertIn("No encoding named … still WinAnsi’s quotes", text)
        # No page tree (file order, fonts unknown): 0x80-0x9F still decode as WinAnsi.
        no_tree = extract_pdf(build_pdf([(4, b"", b"BT (A sentence about the employee\\222s form, Steps 2\\2264.) Tj ET")], trailer=b""))
        self.assertIn("employee’s form, Steps 2–4.", no_tree.text)

    def test_type0_identity_h_fonts_decode_through_a_two_byte_cmap(self):
        # xml2rfc PDFs (RFC 9110, 9293, 9562) set ligatures and some words in Type0 fonts with Identity-H:
        # two-byte glyph codes that only the font's /ToUnicode CMap turns into text.
        cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                b"3 beginbfchar\n<087c> <0066 0069>\n<0003> <0020>\n<0100> <FB00>\nendbfchar\n"
                b"3 beginbfrange\n<0044> <005d> <0061>\n<0024> <0025> [<0041> <0042>]\n<0200> <0201> <FB01>\nendbfrange\nendcmap")
        content = (b"BT /F1 10 Tf 72 720 Td (This document ) Tj /F2 10 Tf <00560053004800460 04C087C00480056> Tj /F1 10 Tf ( the) Tj ET "
                   b"BT /F2 10 Tf 72 700 Td [<00240003005800510047> -200 <000300250003> <020009990048000302010044005700> ] TJ ET "
                   b"BT /F2 10 Tf 72 680 Td <FEFF0100004800460057> Tj /F1 10 Tf ( and the rest of the line.) Tj ET")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 10 0 R /F2 11 0 R >> >> /Contents 4 0 R >>", None),
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>", None),
            (11, b"<< /Type /Font /Subtype /Type0 /BaseFont /NotoSerif /Encoding /Identity-H /DescendantFonts [12 0 R]"
                 b" /ToUnicode 13 0 R >>", None),
            (12, b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /NotoSerif >>", None),
            (13, b"", cmap),
        ]
        result = extract_pdf(build_pdf(objects))
        lines = [line for line in result.text.splitlines() if line]
        self.assertEqual(lines[0], "This document specifies the")  # the fi ligature glyph <087c> maps to <0066 0069>
        # A ﬁ..ﬂ range gives "fi", "fl" (not "fi", "fj"); the unmapped glyph 0x0999 and an odd trailing byte are dropped.
        self.assertEqual(lines[1], "A und B fie flat")
        self.assertEqual(lines[2], "ffect and the rest of the line.")  # FE FF here are glyph bytes, not a UTF-16 mark
        # The same font without a CMap: glyph numbers are not text and are dropped rather than read as Latin-1.
        bare = build_pdf(objects[:5] + [(11, objects[5][1].replace(b" /ToUnicode 13 0 R", b""), None)])
        self.assertEqual([line for line in extract_pdf(bare).text.splitlines() if line][0], "This document the")

    def test_two_byte_codes_are_read_one_by_one(self):
        # Glyph numbers D800-DFFF are ordinary two-byte codes: decoding the string as UTF-16 joined <D800 DC00> into
        # one character (U+10000), which the CMap does not map. A CMap destination that is a tab, CR or LF (Skia maps
        # its space glyph that way) is a space; an oversized range is skipped without dropping the entries after it.
        cmap = (b"begincmap\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                b"4 beginbfchar\n<0101> <0061>\n<D800> <0062>\n<DC00> <0063>\n<0003> <000D>\nendbfchar\n"
                b"3 beginbfrange\n<0000> <FFFF> <4E00>\n<0200> <0201> <0064>\n<0004> <0004> [<0009>]\nendbfrange\nendcmap")
        content = (b"BT /F1 10 Tf 72 720 Td (A line of ordinary words before the two-byte font starts.) Tj ET "
                   b"BT /F2 10 Tf 72 700 Td <0101 D800 DC00 0101 0003 0200 0201 0004 0101> Tj ET")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 10 0 R /F2 11 0 R >> >> /Contents 4 0 R >>", None),
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", None),
            (11, b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /ToUnicode 13 0 R >>", None),
            (13, b"", cmap),
        ]
        lines = [line for line in extract_pdf(build_pdf(objects)).text.splitlines() if line]
        self.assertEqual(lines[1], "abca de a")

    def test_words_come_from_glyph_widths_not_from_moves(self):
        # Chrome (Skia) draws every glyph after its own Td, under a flipped CTM: a space was emitted at each move
        # ("P y t h o n"). A move is a word space only when it leaves a gap after the glyphs already drawn, measured
        # with the font's /Widths (simple font) or /W and /DW (CIDFont), Tc and Tz included.
        def glyphs(text, adv, space):
            out = b""
            for i, ch in enumerate(text):
                if ch == " ":
                    continue
                gap = adv + (space if i and text[i - 1] == " " else 0) if i else 0
                out += (b"%g 0 Td " % gap if i else b"") + b"(" + ch.encode() + b") Tj "
            return out
        widths = b" ".join([b"250"] + [b"500"] * 94)  # codes 32-126: a space a quarter em wide, the rest half an em
        cmap = (b"begincmap\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                b"1 beginbfrange\n<0001> <001A> <0061>\nendbfrange\nendcmap")
        content = (b"q .75 0 0 -.75 0 792 cm BT /F1 10 Tf 1 0 0 -1 72 100 Tm " + glyphs("Python", 5, 2.5) + b"ET "
                   b"BT /F1 10 Tf 1 0 0 -1 72 130 Tm " + glyphs("Designed by Guido van Rossum", 5, 2.5) + b"ET "
                   b"BT /F2 10 Tf 1 0 0 -1 72 160 Tm <0003> Tj 6 0 Td <000F> Tj 6 0 Td <0004> Tj 9 0 Td <0014> Tj ET "
                   b"BT /F1 10 Tf 3 Tc 1 0 0 -1 72 190 Tm (A) Tj 8 0 Td (B) Tj 8 0 Td (C) Tj 0 Tc 50 Tz 11 0 Td (D) Tj "
                   b"5.5 0 Td (E) Tj ET Q "
                   b"BT /F3 10 Tf 72 400 Td (Without widths a move along the line) Tj 30 0 Td (is still a space.) Tj ET")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 10 0 R /F2 11 0 R /F3 14 0 R >> >>"
                b" /Contents 4 0 R >>", None),
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /TrueType /BaseFont /Arial /FirstChar 32 /LastChar 126 /Widths 15 0 R >>", None),
            (15, b"[" + widths + b"]", None),
            (11, b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /DescendantFonts [12 0 R]"
                 b" /ToUnicode 13 0 R >>", None),
            (12, b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /X /DW 1000 /W [3 [600] 4 4 400 15 20 600] >>", None),
            (13, b"", cmap),
            (14, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", None),
        ]
        lines = [line for line in extract_pdf(build_pdf(objects)).text.splitlines() if line]
        self.assertEqual(lines[:4], ["Python", "Designed by Guido van Rossum", "cod t", "ABC D E"])
        self.assertEqual(lines[4], "Without widths a move along the line is still a space.")

    def test_lines_come_from_baselines_not_from_text_objects(self):
        # Word ends a text object after every run and starts the next with its own Tm on the same baseline: each ET
        # and Tm broke the line ("informatio" / "n from", "case" / "-" / "patients"). A line break now needs the
        # baseline to move by half an em; Word's gaps between Japanese and Latin runs ("2024 年") are not spaces.
        def run(font, x, y, text, tc=b""):
            return b"BT /%s 12 Tf 1 0 0 1 %g %g Tm %s[(%s)] TJ ET " % (font, x, y, tc, text)
        content = (b"q 0 0 595 842 re W n " + run(b"F1", 72, 700, b"WHO received further detailed informatio") + b"Q q "
                   + run(b"F1", 72 + 40 * 6, 700, b"n from the National") + b"Q "
                   + run(b"F1", 72, 685.5, b"a total of 44 case") + run(b"F1", 72 + 18 * 6, 685.5, b"-")
                   + run(b"F1", 72 + 19 * 6, 685.5, b"patients with pneumonia")
                   + run(b"F1", 72, 671, b"202", b"0.828 Tc") + run(b"F1", 72 + 3 * 6.828, 671, b"4", b"0 Tc")
                   + run(b"F2", 72 + 4 * 6.828 + 6, 671, b"\x00\x01") + run(b"F1", 72 + 4 * 6.828 + 24, 671, b"1")
                   + run(b"F2", 72 + 4 * 6.828 + 36, 671, b"\x00\x02")
                   + b"BT /F1 12 Tf 1 0 0 1 72 650 Tm (A new line: the baseline moved) Tj 180 -2 Td (, a slight shift did not.) Tj ET")
        cmap = (b"begincmap\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                b"2 beginbfchar\n<0001> <5E74>\n<0002> <6708>\nendbfchar\nendcmap")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 10 0 R /F2 11 0 R >> >> /Contents 4 0 R >>", None),
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /TrueType /BaseFont /Courier /FirstChar 32 /Widths [" + b"500 " * 95 + b"] >>", None),
            (11, b"<< /Type /Font /Subtype /Type0 /BaseFont /MSMincho /Encoding /Identity-H /DescendantFonts [12 0 R]"
                 b" /ToUnicode 13 0 R >>", None),
            (12, b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /MSMincho >>", None),
            (13, b"", cmap),
        ]
        lines = [line for line in extract_pdf(build_pdf(objects)).text.splitlines() if line]
        self.assertEqual(lines, ["WHO received further detailed information from the National",
                                 "a total of 44 case-patients with pneumonia", "2024年1月",
                                 "A new line: the baseline moved, a slight shift did not."])

    def test_literal_string_escapes(self):
        from fresh_web.pdf import _unescape_literal

        self.assertEqual(_unescape_literal(b"a\\n\\r\\t\\b\\f\\(\\)\\\\b"), "a\n\r\t\b\f()\\b")
        self.assertEqual(_unescape_literal(b"\\101\\1012\\7\\0539\\777"), "AA2\x07+9\xff")  # 1-3 octal digits
        self.assertEqual(_unescape_literal(b"con\\\ntinued \\\r\nline, \\x kept, end\\"), "continued \nline, x kept, end\\")
        started = time.monotonic()
        self.assertEqual(len(_unescape_literal(b"a" * 4_000_000 + b"\\n")), 4_000_001)  # was a Python loop per byte
        self.assertLess(time.monotonic() - started, 0.1)

    def test_actual_text_replaces_the_glyphs_it_covers(self):
        # Cairo (RFC PDFs) and Chrome wrap ligatures and symbols in /Span <</ActualText ...>> BDC ... EMC; a glyph with
        # no /ToUnicode entry is read from it. Nested and plain (BMC) sequences, a UTF-16 and a PDFDocEncoding text.
        content = (b"BT /F1 12 Tf 72 700 Td (The ) Tj /Span <</Lang (en) /ActualText <FEFF00660069> /MCID 3>> BDC "
                   b"/F2 12 Tf <0123> Tj /Sub BMC <0456> Tj EMC EMC /F1 12 Tf (rst and the ) Tj "
                   b"/Span <</ActualText (\\376\\377\\000f\\000l)>> BDC (\\002) Tj EMC (ow of the text continues.) Tj "
                   b"/P BMC ( Plain marked content stays.) Tj EMC ET")
        objects = [
            (1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
            (3, b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 10 0 R /F2 11 0 R >> >> /Contents 4 0 R >>", None),
            (4, b"", content),
            (10, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", None),
            (11, b"<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H >>", None),
        ]
        self.assertEqual(extract_pdf(build_pdf(objects)).text,
                         "The first and the flow of the text continues. Plain marked content stays.")

    def test_a_text_object_may_span_content_streams(self):
        objects = [(1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R] >>", None),
                   (3, b"<< /Type /Page /Parent 2 0 R /Contents [4 0 R 5 0 R] >>", None),
                   (4, b"", b"BT /F1 12 Tf 72 700 Td (The first half of a sentence) Tj"),
                   (5, b"", b"( and the rest of it, drawn by the next stream.) Tj ET")]
        self.assertEqual(extract_pdf(build_pdf(objects)).text,
                         "The first half of a sentence and the rest of it, drawn by the next stream.")

    def test_many_non_text_streams_do_not_hide_later_pages(self):
        # RFC 9110's PDF has 3,500 form XObjects (empty link appearances) before most page content: counting
        # them against the stream cap dropped the Abstract and the first sections without a word.
        tree = [(1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [3 0 R 5 0 R] >>", None),
                (3, b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>", None),
                (4, b"", b"BT (Abstract: the first page of the document comes first.) Tj ET")]
        junk = [(100 + i, b"<< /Type /XObject /Subtype /Form /BBox [0 0 9 9] /Length 4 >>\nstream\n q Q\nendstream", None)
                for i in range(1800)]
        junk += [(2000 + i, b"<< /Subtype /Image /Width 1 /Height 1 /Length 1 >>\nstream\nx\nendstream", None) for i in range(1300)]
        last = [(5, b"<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>", None),
                (6, b"", b"BT (The second page closes the document.) Tj ET")]
        result = extract_pdf(build_pdf(junk + tree + last, compress=False))
        self.assertEqual(result.text.splitlines(), ["Abstract: the first page of the document comes first.",
                                                    "The second page closes the document."])
        self.assertFalse(result.truncated)
        # More streams that could hold text than the scan takes: the page's content is found from its object offset.
        cmaps = [(2000 + i, b"", b"begincmap endcmap") for i in range(3100)]
        result = extract_pdf(build_pdf(cmaps + tree + last, compress=False))
        self.assertIn("The second page closes the document.", result.text)
        self.assertTrue(result.page_order)
        self.assertFalse(result.truncated)

    def test_cut_text_is_flagged(self):
        from fresh_web import pdf

        kids = b" ".join(b"%d 0 R" % (10 + 2 * i) for i in range(pdf._MAX_STREAMS + 5))
        objects = [(1, b"<< /Type /Catalog /Pages 2 0 R >>", None), (2, b"<< /Type /Pages /Kids [" + kids + b"] >>", None)]
        for i in range(pdf._MAX_STREAMS + 5):
            objects.append((10 + 2 * i, b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R >>" % (11 + 2 * i), None))
            objects.append((11 + 2 * i, b"", b"BT (Page number %d of a very long document.) Tj ET" % i))
        data = build_pdf(objects, compress=False)
        result = extract_pdf(data)
        self.assertIn("Page number 0 of", result.text)
        self.assertNotIn("Page number %d of" % (pdf._MAX_STREAMS + 4), result.text)
        self.assertTrue(result.truncated)
        r = Reader(test_config(), FakeFetcher({"https://p.test/long.pdf": (200, {"Content-Type": "application/pdf"}, data)}),
                   DiskCache(None, enabled=False))
        self.assertTrue(any(n.startswith("PDF truncated") for n in r.read("https://p.test/long.pdf").notes))
        self.assertFalse(extract_pdf(make_pdf([b"A short document that the parser reads in full."])).truncated)

    def test_pdf_dates(self):
        from fresh_web.pdf import _pdf_date

        self.assertEqual(_pdf_date("D:20170612001231+02'00'"), "2017-06-12T00:12:31+02:00")
        self.assertEqual(_pdf_date("D:2023-01-01"), "2023-01-01T00:00:00+00:00")  # not a -01:00 offset
        self.assertEqual(_pdf_date("D:2023-05-17"), "2023-05-17T00:00:00+00:00")
        self.assertEqual(_pdf_date("2023-05-17T10:20:30+02:00"), "2023-05-17T10:20:30+02:00")
        self.assertEqual(_pdf_date("D:20231345996161Z"), "")  # month 13: not a date
        self.assertEqual(_pdf_date("D:2026"), "2026-01-01T00:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
