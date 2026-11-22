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

    def test_an_unterminated_string_ends_the_stream(self):
        self.assertEqual(list(_tokens(b"(ok) Tj (never closes ( Tj")), [b"(ok)", b"Tj"])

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
