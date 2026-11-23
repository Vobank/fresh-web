"""The offline research-relevance benchmark (python -m fresh_web.bench): bench/relevance, bench/holdout, bench/probes.

The thresholds sit just below what the current algorithm measures (one more miss of each kind still
passes), so an improvement needs no change here and a regression fails. When the algorithm gets better,
raise them to the new numbers printed by ``python -m fresh_web.bench``.

All three sets were used while the rules were developed: the benchmark from the start, the held-out set
(bench/holdout, written by reviewers) for the rules of reviews #24-#27, and the probes (bench/probes, review
#28) for the ablation that removed rules without a clear benefit and fixed the katakana and Polish defects.
None of them is an untouched test set; a change that helps one set and hurts another is fitting cases.
"""

from __future__ import annotations

import io
import socket
import unittest
from unittest import mock

from fresh_web import bench

LANGUAGES = {"en", "ru", "de", "es", "fr", "pt", "it", "ja", "zh", "ko", "ar", "uk", "tr", "pl"}
# Benchmark, measured at the commit that added it: precision 78.4 %, recall 72.7 %, on-topic kept 87.5 %,
# golden recall@3 87.5 %, hit@1 97.7 %. After the relevance work that followed: precision 92.3 %, recall
# 87.3 %, on-topic kept 95.5 %, recall@3 94.3 %, hit@1 100 %. After the review #28 ablation, which removed rules
# that only this set needed (how-word, English frame verbs, short-passage penalty): 88.7 / 85.5 / 93.2 / 92.0 /
# 97.7 %; the floors were lowered to one more miss below that.
MINIMUM = {
    "filter_precision": 0.87,
    "filter_recall": 0.83,
    "on_topic_kept": 0.92,
    "recall_at_3": 0.89,
    "hit_at_1": 0.95,
}
# Held-out set, measured when it was added (57 questions, relevance rules of 0c4c668): precision 90.6 %, recall
# 50.9 %, on-topic kept 94.9 %, recall@3 95.6 %, hit@1 94.7 %. After the rules were narrowed: precision 95.2 %,
# recall 70.2 %, on-topic kept 96.6 %, recall@3 96.5 %, hit@1 94.7 %; each floor allows one more miss. With the
# four review #24 probes (61 questions) and the frame-word rules of that review: 95.6 / 70.5 / 96.8 / 96.7 / 96.7 %.
# With the four review #25 probes (65 questions; before its rules 93.6 / 67.7 / 95.5 / 95.4 / 95.4 %) and the
# katakana-name and Polish name rules of that review: 95.9 / 72.3 / 97.0 / 96.9 / 96.9 %. With the thirteen review
# #26 probes (78 questions; before its rules 88.1 / 75.6 / 90.0 / 89.7 / 89.7 %) and its katakana spelling and
# Polish case-ending rules: 95.2 / 76.9 / 96.2 / 96.2 / 96.2 %. With the nine review #27 probes (87 questions; before
# its rules 93.8 / 70.1 / 95.5 / 95.4 / 93.1 %) and its whole-word katakana spellings: 95.8 / 79.3 / 96.6 / 96.6 / 96.6 %.
# After the review #28 ablation (hyphen-less names removed: the Wi-Fi 7 page is a miss again): 94.6 / 80.5 / 95.5 /
# 96.0 / 96.6 %; each floor one more miss below (recall raised from 75 %, on-topic kept lowered from 95 %).
MINIMUM_HOLDOUT = {
    "filter_precision": 0.93,
    "filter_recall": 0.79,
    "on_topic_kept": 0.94,
    "recall_at_3": 0.94,
    "hit_at_1": 0.95,
}
# Probes (review #28: 60 questions, one page each), measured at 86b0a3a: 50.0 / 83.3 / 64.3 / 64.3 / 64.3 %; before
# the ablation (9af51f7): 42.9 / 66.7 / 61.9 / 61.9 / 61.9 %; after it: 68.0 / 94.4 / 81.0 / 81.0 / 81.0 %. Each floor
# allows one more miss.
MINIMUM_PROBES = {
    "filter_precision": 0.65,
    "filter_recall": 0.89,
    "on_topic_kept": 0.78,
    "recall_at_3": 0.78,
    "hit_at_1": 0.78,
}


def _no_network(*args, **kwargs):
    raise AssertionError("the benchmark must not touch the network")


class BenchDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.questions = bench.load()
        cls.holdout = bench.load(bench.HOLDOUT_DIR)
        cls.probes = bench.load(bench.PROBES_DIR)

    def test_every_language_is_covered(self):
        langs = {q["lang"] for q in self.questions}
        self.assertEqual(langs, LANGUAGES)
        self.assertGreaterEqual(len(self.questions), 40)
        for lang in LANGUAGES:
            self.assertGreaterEqual(sum(q["lang"] == lang for q in self.questions), 3, lang)
        self.assertEqual({q["lang"] for q in self.holdout}, LANGUAGES)
        self.assertGreaterEqual(len(self.holdout), 50)

    def _check_pages(self, questions, min_pages, min_chars, tags, ids, urls, max_pages=5):
        for q in questions:
            self.assertNotIn(q["id"], ids)
            ids.add(q["id"])
            self.assertTrue(q["question"].strip(), q["id"])
            if tags:
                self.assertTrue(q.get("tags"), q["id"])
            self.assertTrue(min_pages <= len(q["pages"]) <= max_pages, q["id"])
            if min_pages > 1:
                self.assertTrue(any(p["on_topic"] for p in q["pages"]), q["id"])
            for p in q["pages"]:
                where = f"{q['id']}: {p['url']}"
                self.assertNotIn(p["url"], urls, where)
                urls.add(p["url"])
                self.assertTrue(p["title"].strip(), where)
                self.assertTrue(min_chars <= len(p["text"]) <= 2000, f"{where}: {len(p['text'])} chars")
                if p["on_topic"]:
                    self.assertIn(p["golden"], p["text"], where)
                else:
                    self.assertNotIn("golden", p, where)

    def test_pages_are_well_formed(self):
        ids, urls = set(), set()
        self._check_pages(self.questions, 3, 300, True, ids, urls)
        # The held-out questions are shorter (2-3 pages, each with an off-topic page) and untagged; ids and
        # URLs must not repeat across the two sets.
        self._check_pages(self.holdout, 2, 200, False, ids, urls)
        for q in self.holdout:
            self.assertTrue(any(not p["on_topic"] for p in q["pages"]), q["id"])
        # The probes are one page each, on- or off-topic (review #28).
        self._check_pages(self.probes, 1, 200, False, ids, urls, max_pages=1)
        self.assertGreaterEqual(len(self.probes), 60)
        self.assertTrue(any(q["pages"][0]["on_topic"] for q in self.probes))
        self.assertTrue(any(not q["pages"][0]["on_topic"] for q in self.probes))


class BenchThresholdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(socket.socket, "connect", _no_network), \
                mock.patch.object(socket, "create_connection", _no_network), \
                mock.patch.object(socket, "getaddrinfo", _no_network):
            cls.summary, cls.rows = bench.run()
            cls.holdout_summary, cls.holdout_rows = bench.run(bench.HOLDOUT_DIR)
            cls.probes_summary, cls.probes_rows = bench.run(bench.PROBES_DIR)

    def _check(self, summary, minimum, name):
        for metric, floor in minimum.items():
            with self.subTest(set=name, metric=metric):
                self.assertGreaterEqual(summary[metric], floor,
                                        f"{name}: {metric} fell to {summary[metric]:.1%} (minimum {floor:.0%}); "
                                        f"run `python -m fresh_web.bench --set {name} -v` to see the misses")

    def test_minimum_quality(self):
        self._check(self.summary, MINIMUM, "benchmark")
        self._check(self.holdout_summary, MINIMUM_HOLDOUT, "held-out")
        self._check(self.probes_summary, MINIMUM_PROBES, "probes")

    def test_every_page_is_judged(self):
        self.assertEqual(self.summary["pages"], sum(len(q["pages"]) for q in bench.load()))
        self.assertEqual(self.holdout_summary["pages"], sum(len(q["pages"]) for q in bench.load(bench.HOLDOUT_DIR)))
        self.assertEqual(self.probes_summary["pages"], sum(len(q["pages"]) for q in bench.load(bench.PROBES_DIR)))

    def test_report_and_json_output(self):
        report = bench.report(self.summary, self.rows, verbose=True)
        for heading in ("off-topic filter precision", "golden recall@3", "total time", "language", "hard case"):
            self.assertIn(heading, report)
        for lang in LANGUAGES:
            self.assertRegex(report, rf"(?m)^{lang} ")
        with mock.patch("sys.stdout", new=mock.Mock(buffer=io.BytesIO())) as stdout:
            self.assertEqual(bench.main(["--json", "--lang", "ja"]), 0)
        out = stdout.buffer.getvalue()
        self.assertIn(b'"recall_at_3"', out)
        self.assertIn(b'"benchmark"', out)
        self.assertIn(b'"held-out"', out)
        self.assertIn(b'"probes"', out)
        with mock.patch("sys.stdout", new=mock.Mock(buffer=io.BytesIO())) as stdout:
            self.assertEqual(bench.main(["--set", "held-out", "--lang", "ko"]), 0)
        out = stdout.buffer.getvalue().decode("utf-8")
        self.assertIn("held-out: 2 questions", out)
        self.assertNotIn("benchmark", out)

    def test_research_select_is_restored(self):
        from fresh_web import research
        self.assertEqual(research.select.__name__, "select")


if __name__ == "__main__":
    unittest.main()
