"""Review #15: PDF content-stream tokens - literal strings are scanned by hand, in linear time and memory."""

import threading
import time
import tracemalloc
import unittest

from fresh_web.pdf import _tokens


class LiteralStringTests(unittest.TestCase):
    def test_nesting_escapes_and_other_tokens(self):
        toks = list(_tokens(b"BT /F1 12 Tf (a (nested (deep)) \\) x) Tj [(A) -20 (B)] TJ <4142> Tj ET"))
        self.assertIn(b"(a (nested (deep)) \\) x)", toks)
        self.assertEqual(toks[:4], [b"BT", b"/F1", b"12", b"Tf"])
        self.assertIn(b"<4142>", toks)
        self.assertEqual(toks[-1], b"ET")

    def test_a_stray_open_paren_does_not_end_the_stream(self):
        # review #16: a "(" that never closes is a stray byte - the text after it is still read
        self.assertEqual(list(_tokens(b"(ok) Tj (never closes ( Tj")), [b"(ok)", b"Tj", b"never", b"closes", b"Tj"])

    def test_inline_image_data_and_comments_are_skipped(self):
        stream = b"q BI /W 2 /H 2 ID \x28\x5b\xff\x00 EI Q BT (After the image) Tj ET % draft (v2\nBT (Second) Tj ET"
        toks = list(_tokens(stream))
        self.assertIn(b"(After the image)", toks)
        self.assertIn(b"(Second)", toks)
        self.assertNotIn(b"[", toks)  # the "[" inside the image data is not an array

    def test_ascii_filtered_inline_images_and_missing_ei(self):
        # review #17: "~>EI" / ">EI" (ASCII85 / ASCIIHex data) and "EI\0" end the image; no EI at all reads on
        for stream in (b"BI /F /A85 ID 4142~>EI BT (after) Tj ET", b"BI ID 41>EI BT (after) Tj ET",
                       b"BI ID ab EI\x00BT (after) Tj ET", b"BI ID no end here BT (after) Tj ET"):
            self.assertIn(b"(after)", list(_tokens(stream)), stream)

    def test_many_inline_images_without_ei_stay_linear(self):
        # review #18: every ID after a failed search for EI must not search the rest of the stream again
        stream = b"BT (start) Tj ET " + b"ID " * 300000
        started = time.perf_counter()
        toks = list(_tokens(stream))
        self.assertLess(time.perf_counter() - started, 2.0)  # was ~20 s (quadratic)
        self.assertIn(b"(start)", toks)

    def test_unbalanced_strings_never_cut_a_long_page(self):
        # review #19: two "(smile :-( ok)" near the top of a big stream used to exhaust a byte budget and drop the rest
        stream = (b"BT (Intro) Tj ET BT (smile :-( ok) Tj (again :-( ok) Tj ET "
                  + b"BT (Body words of the page go here) Tj ET\n" * 20000 + b"BT (Hello end) Tj ET")
        toks = list(_tokens(stream))
        self.assertEqual(toks[-3:], [b"(Hello end)", b"Tj", b"ET"])

    def test_names_ending_in_a_backslash_do_not_cost_later_strings(self):
        # review #20: "/x\(" makes the main tokenizer see a bare "(" that earlier scans read as an escape
        stream = b"/x\\(" * 8 + b" BT (Don\\'t lose me) Tj (nested (parens) here) Tj ET" * 200 + b" BT (end) Tj ET"
        toks = list(_tokens(stream))
        self.assertIn(b"(Don\\'t lose me)", toks)
        self.assertIn(b"(nested (parens) here)", toks)
        self.assertEqual(toks[-3:], [b"(end)", b"Tj", b"ET"])

    def test_a_scan_stops_at_the_deadline(self):
        stream = b"(" * 4_000_000
        started = time.perf_counter()
        list(_tokens(stream, time.monotonic() + 0.3))
        self.assertLess(time.perf_counter() - started, 1.5)

    def test_many_stray_parens_stay_linear(self):
        stream = b"BT (" * 20000 + b"(end) Tj ET"
        started = time.perf_counter()
        list(_tokens(stream))
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_escaped_parentheses_cannot_make_the_scan_quadratic(self):
        stream = b"BT (Hello) Tj ET\nBT (" + b"\\(" * 64000 + b" Tj ET"
        ticks = [0]
        stop = [False]

        def ticker():
            while not stop[0]:
                ticks[0] += 1
                time.sleep(0.01)

        t = threading.Thread(target=ticker, daemon=True)
        t.start()
        started = time.perf_counter()
        toks = list(_tokens(stream))
        took = time.perf_counter() - started
        stop[0] = True
        t.join()
        self.assertLess(took, 1.0)  # was ~25 s for a 62 KB stream, holding the GIL
        self.assertIn(b"(Hello)", toks)

    def test_a_huge_literal_needs_little_memory(self):
        stream = b"(" + b"ab" * 1_000_000 + b") Tj"
        tracemalloc.start()
        try:
            toks = list(_tokens(stream))
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(len(toks), 2)
        self.assertLess(peak, 16 * 1024 * 1024)  # the backtracking regex needed ~450 MB for this


if __name__ == "__main__":
    unittest.main()
