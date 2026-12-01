import unittest
from datetime import datetime, timezone

from fresh_web.fetcher import FetchError
from fresh_web.search import SearchResult
from fresh_web.tools import TOOLS, call_tool, format_verify
from fresh_web.verify import CONTRADICTS, SUPPORTS, UNCLEAR, build_queries, classify, extract_facts, run_verify

from .test_research_tools import FakeRuntime, page

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
CLAIM = "Python 3.15 was released in October 2026"


class FactTests(unittest.TestCase):
    def test_facts(self):
        f = extract_facts("Released on 2026-10-25, version 3.15.2, 1,400 downloads. It may change.")
        self.assertEqual((f.years, f.months, f.numbers), ({"2026"}, {10}, {"3.15.2", "1400"}))
        self.assertTrue(f.hedged)
        self.assertFalse(extract_facts("It is not only fast").negated)
        self.assertTrue(extract_facts("It wasn't released").negated)
        self.assertEqual(extract_facts("You may go").months, set())  # modal verb
        self.assertEqual(extract_facts("on May 5, 2026").months, {5})

    def test_queries(self):
        qs = build_queries(CLAIM)
        self.assertTrue(2 <= len(qs) <= 3)
        self.assertEqual(qs[0], CLAIM)
        self.assertTrue(all("3.15" in q and "2026" in q for q in qs))
        self.assertTrue(any("false" in q or "myth" in q for q in qs))
        neg = build_queries("Python 3.15 was not released in October 2026")
        self.assertTrue(any("not" not in q.lower().split() for q in neg[1:]))


class ClassifyTests(unittest.TestCase):
    def label(self, text, claim=CLAIM):
        v = classify(claim, text)
        return v.label if v else None

    def test_supports(self):
        self.assertEqual(self.label("Python 3.15 was released on October 1, 2026 with a new JIT."), SUPPORTS)
        self.assertEqual(self.label("Python 3.15.2 was released in October 2026."), SUPPORTS)

    def test_contradicts_on_date_and_negation(self):
        self.assertEqual(self.label("Python 3.15 was released in October 2025."), CONTRADICTS)
        self.assertEqual(self.label("Python 3.15 was released in March 2026."), CONTRADICTS)
        self.assertEqual(self.label("Python 3.15 was not released in October 2026."), CONTRADICTS)
        self.assertEqual(self.label("The claim that Python 3.15 was released in October 2026 is a myth."), CONTRADICTS)
        self.assertEqual(self.label("Python 3.15 was released in October 2026.", "Python 3.15 was not released in October 2026"), CONTRADICTS)

    def test_prerelease_post_does_not_support_a_release_claim(self):
        claim = "Python 3.15 was released in October 2026"
        for text in ("Python 3.15.0 alpha 1 was released on October 14, 2026.",
                     "Python 3.15.0a1 was released in October 2026.",
                     "Python 3.15.0 release candidate 1 was released in October 2026.",
                     "The Python 3.15 beta was released in October 2026."):
            self.assertEqual(self.label(text, claim), UNCLEAR, text)
        # The final release still supports it, and a claim about the pre-release itself is left alone.
        self.assertEqual(self.label("Python 3.15.0 was released in October 2026.", claim), SUPPORTS)
        self.assertEqual(self.label("Python 3.15.0 alpha 1 was released in October 2026.",
                                    "Python 3.15 alpha 1 was released in October 2026"), SUPPORTS)

    def test_conservative(self):
        self.assertEqual(self.label("Python 3.15 may be released in October 2026, reportedly."), UNCLEAR)
        self.assertEqual(self.label("Python 3.15 was released."), UNCLEAR)  # no date to compare
        self.assertIsNone(self.label("Gardening in October is nice."))
        # A different year about another subject (other version number) is not a contradiction.
        self.assertEqual(self.label("Python 3.14 was released in October 2025.", CLAIM), UNCLEAR)
        # Different plain number with only partial overlap stays unclear.
        self.assertEqual(self.label("Python 3.14 was released in 2026."), UNCLEAR)


def _runtime(pages):
    results = [SearchResult(f"Src {i}", url) for i, url in enumerate(pages)]
    return FakeRuntime(results, pages)


class RunTests(unittest.TestCase):
    def test_run_and_format(self):
        filler = "\n\n".join(f"Unrelated paragraph {i} about gardening and weather." for i in range(10))
        pages = {
            "https://a.test/1": page("https://a.test/1", filler + "\n\nPython 3.15 was released on October 1, 2026.\n\n" + filler, title="A"),
            "https://b.test/1": page("https://b.test/1", filler + "\n\nPython 3.15 was released in October 2025, long ago.\n\n" + filler, title="B"),
            "https://c.test/1": FetchError("http", "HTTP 403"),
            "https://d.test/1": page("https://d.test/1", "x" * 300, title="D"),
        }
        rt = _runtime(pages)
        res = run_verify(rt, CLAIM, max_sources=4)
        self.assertEqual(len(rt.search.calls), len(res.queries))
        labels = {e.index: e.verdict.label for e in res.evidence}
        self.assertEqual(sorted(labels.values()), [CONTRADICTS, SUPPORTS])
        text = format_verify(res, now=NOW)
        self.assertIn("1 source appears to support, 1 appears to contradict", text)
        self.assertIn("not a verdict", text)
        self.assertNotRegex(text, r"(?i)\b(confirmed|proven|definitely|is true|is false)\b")
        self.assertIn("published 2026-11-20T10:00Z (1d ago)", text)
        self.assertIn("https://a.test/1", text)
        self.assertIn("> Python 3.15 was released on October 1, 2026.", text)
        self.assertIn("Could not read:", text)

    def test_reference_lists_and_mixed_sources(self):
        refs = 'Wouters, T. "PEP 693 - Python 3.12 Release Schedule". Retrieved July 16, 2023. Python 3.12 released in July 2023.'
        body = "Filler text here. " * 20
        rt = _runtime({"https://a.test/1": page("https://a.test/1", body + "\n\n" + refs + "\n\n" + body)})
        self.assertEqual(run_verify(rt, "Python 3.12 was released in October 2023").evidence, [])
        gap = "\n\n".join([body] * 3)
        mixed = f"Python 3.15 was released in October 2026.\n\n{gap}\n\nOthers say Python 3.15 was not released in October 2026."
        rt = _runtime({"https://a.test/1": page("https://a.test/1", mixed + "\n\n" + body)})
        self.assertIn("1 mixed", format_verify(run_verify(rt, CLAIM), now=NOW))

    def test_nothing_relevant(self):
        rt = _runtime({"https://a.test/1": page("https://a.test/1", "Gardening and weather notes. " * 20)})
        text = format_verify(run_verify(rt, CLAIM), now=NOW)
        self.assertIn("says nothing about whether it is true", text)

    def test_tool_registered_and_validated(self):
        self.assertIn("web_verify", [t["name"] for t in TOOLS])
        rt = _runtime({})
        out, err = call_tool(rt, "web_verify", {})
        self.assertTrue(err)
        out, err = call_tool(rt, "web_verify", {"claim": "x", "bogus": 1})
        self.assertTrue(err)
        out, err = call_tool(rt, "web_verify", {"claim": CLAIM})
        self.assertFalse(err)
        self.assertIn("Evidence summary", out)


if __name__ == "__main__":
    unittest.main()
