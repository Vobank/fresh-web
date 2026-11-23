"""Offline research-relevance benchmark: ``python -m fresh_web.bench``.

Runs the real ``run_research`` pipeline (candidate picking, off-topic filter, BM25 passage scoring and
selection) on recorded questions and pages, with a fake search engine and reader instead of the network.
Three sets are evaluated:

- the benchmark, ``bench/relevance/*.json``: the cases the relevance rules were developed on;
- the held-out set, ``bench/holdout/*.json``: questions written by reviewers to check the rules; later rules were
  tuned on its misses too, so it is no longer untouched;
- the probes, ``bench/probes/*.json``: one page per question (on- or off-topic) from a later reviewer's probes of
  the katakana and Polish name rules; a question may have only an off-topic page.

For each set it prints:

- off-topic filter precision and recall (the positive class is "page dropped as off-topic"),
- golden recall@3: the share of the answer passages labelled for each question that are among the three
  best-scored passages of the brief, and hit@1 (the best passage contains an answer), both over the questions
  that have an on-topic page,
- the same per language and per hard-case tag, and the total time.

    python -m fresh_web.bench                  # summary tables of all sets
    python -m fresh_web.bench -v               # also every miss: wrongly filtered pages, golden passages not in the top 3
    python -m fresh_web.bench --json           # machine-readable result
    python -m fresh_web.bench --lang ru        # one language
    python -m fresh_web.bench --set held-out   # one set
    python -m fresh_web.bench --data DIR       # another directory of <lang>.json files
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from . import research
from .config import Config
from .reader import Page
from .search import SearchOutcome, SearchResult

DATA_DIR = Path(__file__).resolve().parent.parent / "bench" / "relevance"
HOLDOUT_DIR = Path(__file__).resolve().parent.parent / "bench" / "holdout"
PROBES_DIR = Path(__file__).resolve().parent.parent / "bench" / "probes"
SETS = {"benchmark": DATA_DIR, "held-out": HOLDOUT_DIR, "probes": PROBES_DIR}
TOP_K = 3


@dataclass
class QuestionResult:
    id: str
    lang: str
    question: str
    tags: List[str]
    kept_on: int = 0  # on-topic pages kept
    dropped_on: int = 0  # on-topic pages dropped as off-topic (filter false positives)
    dropped_off: int = 0  # off-topic pages dropped (true positives)
    kept_off: int = 0  # off-topic pages kept (false negatives)
    goldens: int = 0
    golden_hits: int = 0  # goldens found in the top TOP_K passages
    hit1: bool = False
    seconds: float = 0.0
    misses: List[str] = field(default_factory=list)

    @property
    def recall_at_k(self) -> float:
        return self.golden_hits / min(TOP_K, self.goldens) if self.goldens else 1.0


def load(data_dir: Path = DATA_DIR, langs: Sequence[str] = ()) -> List[dict]:
    """Questions of every ``<lang>.json`` file, each with its file's ``lang``."""
    questions: List[dict] = []
    for path in sorted(data_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if langs and data["lang"] not in langs:
            continue
        for q in data["questions"]:
            questions.append(dict(q, lang=data["lang"]))
    return questions


class _Search:
    def __init__(self, results: List[SearchResult]) -> None:
        self.results = results

    def search(self, query, kind="web", freshness="any", max_results=8, include_domains=(), exclude_domains=()):
        return SearchOutcome(query, kind, freshness, list(self.results), {"bench": len(self.results)})


class _Reader:
    def __init__(self, pages: Dict[str, Page]) -> None:
        self.pages = pages

    def read(self, url, links="dedupe", use_cache=True, timeout=None, url_check=None) -> Page:
        return self.pages[url]


class _Runtime:
    """What run_research needs from a Runtime: config, search and reader, all offline."""

    def __init__(self, results: List[SearchResult], pages: Dict[str, Page]) -> None:
        self.config = Config(cache_enabled=False, cache_dir=None, host_interval=0.0, respect_robots=False)
        self.search = _Search(results)
        self.reader = _Reader(pages)


@contextmanager
def _scored_passages() -> Iterator[List[Tuple[float, str]]]:
    """Record (score, text) of every passage run_research selects, by wrapping research.select."""
    seen: List[Tuple[float, str]] = []
    original = research.select

    def recording(src, budget):
        chosen = original(src, budget)
        by_text = {}
        for _, score, text in src.passages:
            by_text.setdefault(text, score)
        for text in chosen:
            score = by_text.get(text)
            if score is None:  # cut to fit: "<prefix> …"
                prefix = text[:-2]
                score = next((s for t, s in by_text.items() if t.startswith(prefix)), 0.0)
            seen.append((score, text))
        return chosen

    research.select = recording
    try:
        yield seen
    finally:
        research.select = original


def _norm(text: str) -> str:
    return " ".join(text.split())


def run_question(q: dict) -> QuestionResult:
    out = QuestionResult(q["id"], q["lang"], q["question"], list(q.get("tags", ())))
    results, pages = [], {}
    for p in q["pages"]:
        results.append(SearchResult(p["title"], p["url"]))
        pages[p["url"]] = Page(url=p["url"], final_url=p["url"], status=200, content_type="text/html", kind="html",
                               text=p["text"], title=p["title"])
    started = time.perf_counter()
    with _scored_passages() as scored:
        res = research.run_research(_Runtime(results, pages), q["question"], max_sources=5)
    out.seconds = time.perf_counter() - started
    kept = {s.result.url for s in res.sources}
    dropped = {r.url for r in res.off_topic}
    if res.failures:
        raise RuntimeError(f"{q['id']}: pages failed to load: {[str(e) for _, e in res.failures]}")
    ranked = [_norm(t) for _, t in sorted(scored, key=lambda st: -st[0])]
    top = ranked[:TOP_K]
    for p in q["pages"]:
        if p["on_topic"]:
            out.goldens += 1
            golden = _norm(p["golden"])
            if p["url"] in kept:
                out.kept_on += 1
            elif p["url"] in dropped:
                out.dropped_on += 1
                out.misses.append(f"on-topic page dropped: {p['title']}")
            if any(golden in t for t in top):
                out.golden_hits += 1
            elif p["url"] in kept:
                rank = next((i + 1 for i, t in enumerate(ranked) if golden in t), None)
                where = f"rank {rank}" if rank else "not selected"
                out.misses.append(f"golden not in top {TOP_K} ({where}): {p['title']}")
        elif p["url"] in dropped:
            out.dropped_off += 1
        elif p["url"] in kept:
            out.kept_off += 1
            out.misses.append(f"off-topic page kept: {p['title']}")
    goldens = [_norm(p["golden"]) for p in q["pages"] if p["on_topic"]]
    out.hit1 = bool(ranked) and any(g in ranked[0] for g in goldens)
    return out


def _ratio(num: int, den: int) -> float:
    return num / den if den else 1.0


def summarize(rows: Sequence[QuestionResult]) -> Dict[str, float]:
    tp = sum(r.dropped_off for r in rows)
    fp = sum(r.dropped_on for r in rows)
    fn = sum(r.kept_off for r in rows)
    on = sum(r.kept_on + r.dropped_on for r in rows)
    answered = [r for r in rows if r.goldens]  # questions with an on-topic page
    return {
        "questions": len(rows),
        "pages": sum(r.kept_on + r.dropped_on + r.dropped_off + r.kept_off for r in rows),
        "filter_precision": _ratio(tp, tp + fp),
        "filter_recall": _ratio(tp, tp + fn),
        "on_topic_kept": _ratio(on - fp, on),
        "recall_at_3": sum(r.recall_at_k for r in answered) / len(answered) if answered else 1.0,
        "hit_at_1": _ratio(sum(r.hit1 for r in answered), len(answered)),
        "seconds": sum(r.seconds for r in rows),
    }


def run(data_dir: Path = DATA_DIR, langs: Sequence[str] = ()) -> Tuple[Dict[str, float], List[QuestionResult]]:
    rows = [run_question(q) for q in load(data_dir, langs)]
    return summarize(rows), rows


def _table(title: str, groups: Dict[str, List[QuestionResult]]) -> List[str]:
    lines = [f"{title:<16} {'qs':>3} {'pages':>5} {'filt P':>7} {'filt R':>7} {'on kept':>8} {'R@3':>6} {'hit@1':>6}"]
    for key in groups:
        s = summarize(groups[key])
        lines.append(f"{key:<16} {s['questions']:>3} {s['pages']:>5} {s['filter_precision']:>7.0%} {s['filter_recall']:>7.0%}"
                     f" {s['on_topic_kept']:>8.0%} {s['recall_at_3']:>6.0%} {s['hit_at_1']:>6.0%}")
    return lines


def report(summary: Dict[str, float], rows: Sequence[QuestionResult], verbose: bool = False,
           title: str = "benchmark") -> str:
    by_lang: Dict[str, List[QuestionResult]] = {}
    by_tag: Dict[str, List[QuestionResult]] = {}
    for r in rows:
        by_lang.setdefault(r.lang, []).append(r)
        for t in r.tags:
            by_tag.setdefault(t, []).append(r)
    lines = [
        f"fresh-web research relevance, {title}: {summary['questions']} questions, {summary['pages']} pages, "
        f"{len(by_lang)} languages",
        f"  off-topic filter precision  {summary['filter_precision']:.1%}  (dropped pages that really were off-topic)",
        f"  off-topic filter recall     {summary['filter_recall']:.1%}  (off-topic pages that were dropped)",
        f"  on-topic pages kept         {summary['on_topic_kept']:.1%}",
        f"  golden recall@3             {summary['recall_at_3']:.1%}  (answer passages among the 3 best passages)",
        f"  hit@1                       {summary['hit_at_1']:.1%}  (best passage contains an answer)",
        f"  total time                  {summary['seconds']:.2f} s",
        "",
    ]
    lines += _table("language", dict(sorted(by_lang.items())))
    if by_tag:
        lines.append("")
        lines += _table("hard case", dict(sorted(by_tag.items())))
    if verbose:
        lines.append("")
        for r in rows:
            for m in r.misses:
                lines.append(f"{r.id}: {m}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m fresh_web.bench", description="Offline research relevance benchmark.")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every miss")
    ap.add_argument("--json", action="store_true", help="print the summary and per-question results as JSON")
    ap.add_argument("--lang", action="append", default=[], help="only this language (repeatable)")
    ap.add_argument("--set", choices=list(SETS), action="append", default=[], dest="sets",
                    help="only this set (repeatable; default: all)")
    ap.add_argument("--data", type=Path, help="evaluate this directory of <lang>.json files instead of the sets")
    args = ap.parse_args(argv)
    if args.data:
        chosen = {args.data.name: args.data}
    else:
        chosen = {name: SETS[name] for name in (args.sets or SETS)}
    results = {name: run(path, args.lang) for name, path in chosen.items()}
    if args.json:
        text = json.dumps({name: {"summary": summary,
                                  "questions": [dict(vars(r), recall_at_3=r.recall_at_k) for r in rows]}
                           for name, (summary, rows) in results.items()}, ensure_ascii=False, indent=2)
    else:
        text = "\n\n".join(report(summary, rows, args.verbose, name) for name, (summary, rows) in results.items())
    sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
