"""The offline research-relevance benchmark (bench/relevance, python -m fresh_web.bench).

The thresholds sit just below what the current algorithm measures (one more miss of each kind still
passes), so an improvement needs no change here and a regression fails. When the algorithm gets better,
raise them to the new numbers printed by ``python -m fresh_web.bench``.
"""

from __future__ import annotations

import io
import socket
import unittest
from unittest import mock

from fresh_web import bench

LANGUAGES = {"en", "ru", "de", "es", "fr", "pt", "it", "ja", "zh", "ko", "ar", "uk", "tr", "pl"}
# Measured at the commit that added the benchmark: precision 78.4 %, recall 72.7 %, on-topic kept 87.5 %,
# golden recall@3 87.5 %, hit@1 97.7 %. After the relevance work that followed: precision 92.3 %, recall
# 87.3 %, on-topic kept 95.5 %, recall@3 94.3 %, hit@1 100 %; each floor allows one more miss.
MINIMUM = {
    "filter_precision": 0.90,
    "filter_recall": 0.85,
    "on_topic_kept": 0.94,
    "recall_at_3": 0.93,
    "hit_at_1": 0.97,
}


def _no_network(*args, **kwargs):
    raise AssertionError("the benchmark must not touch the network")


class BenchDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.questions = bench.load()

    def test_every_language_is_covered(self):
        langs = {q["lang"] for q in self.questions}
        self.assertEqual(langs, LANGUAGES)
        self.assertGreaterEqual(len(self.questions), 40)
        for lang in LANGUAGES:
            self.assertGreaterEqual(sum(q["lang"] == lang for q in self.questions), 3, lang)

    def test_pages_are_well_formed(self):
        ids, urls = set(), set()
        for q in self.questions:
            self.assertNotIn(q["id"], ids)
            ids.add(q["id"])
            self.assertTrue(q["question"].strip(), q["id"])
            self.assertTrue(q.get("tags"), q["id"])
            self.assertTrue(3 <= len(q["pages"]) <= 5, q["id"])
            self.assertTrue(any(p["on_topic"] for p in q["pages"]), q["id"])
            for p in q["pages"]:
                where = f"{q['id']}: {p['url']}"
                self.assertNotIn(p["url"], urls, where)
                urls.add(p["url"])
                self.assertTrue(p["title"].strip(), where)
                self.assertTrue(300 <= len(p["text"]) <= 2000, f"{where}: {len(p['text'])} chars")
                if p["on_topic"]:
                    self.assertIn(p["golden"], p["text"], where)
                else:
                    self.assertNotIn("golden", p, where)


class BenchThresholdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(socket.socket, "connect", _no_network), \
                mock.patch.object(socket, "create_connection", _no_network), \
                mock.patch.object(socket, "getaddrinfo", _no_network):
            cls.summary, cls.rows = bench.run()

    def test_minimum_quality(self):
        for metric, floor in MINIMUM.items():
            with self.subTest(metric=metric):
                self.assertGreaterEqual(self.summary[metric], floor,
                                        f"{metric} fell to {self.summary[metric]:.1%} (minimum {floor:.0%}); "
                                        "run `python -m fresh_web.bench -v` to see the misses")

    def test_every_page_is_judged(self):
        self.assertEqual(self.summary["pages"], sum(len(q["pages"]) for q in bench.load()))

    def test_report_and_json_output(self):
        report = bench.report(self.summary, self.rows, verbose=True)
        for heading in ("off-topic filter precision", "golden recall@3", "total time", "language", "hard case"):
            self.assertIn(heading, report)
        for lang in LANGUAGES:
            self.assertRegex(report, rf"(?m)^{lang} ")
        with mock.patch("sys.stdout", new=mock.Mock(buffer=io.BytesIO())) as stdout:
            self.assertEqual(bench.main(["--json", "--lang", "ja"]), 0)
        self.assertIn(b'"recall_at_3"', stdout.buffer.getvalue())

    def test_research_select_is_restored(self):
        from fresh_web import research
        self.assertEqual(research.select.__name__, "select")


if __name__ == "__main__":
    unittest.main()
