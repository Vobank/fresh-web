"""web_verify: look for passages that appear to support or contradict a claim.

Everything here is lexical and deterministic: numbers, years, months and negation words are compared, no model
is called. The labels are hints for the reader ("appears to support"), never verdicts, and anything that is not
clear-cut is labelled "unclear".
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .fetcher import FetchError
from .reader import Page
from .research import READ_DEADLINE, pick_candidates, split_passages, tokenize
from .runtime import Runtime
from .search import SearchOutcome, SearchResult
from .urls import canonical

SUPPORTS, CONTRADICTS, UNCLEAR = "supports", "contradicts", "unclear"
MAX_CLAIM = 400
MIN_COVERAGE = 0.5          # share of the claim's terms a passage must contain to be considered at all

_MONTHS = {m: i for i, names in enumerate(
    ["jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
     "sep sept september", "oct october", "nov november", "dec december"], 1) for m in names.split()}
_MONTH_RE = re.compile(r"\b(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b\.?", re.I)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)*")
_NEGATIONS = re.compile(
    r"(?<!\w)(?:not|no|never|none|neither|nor|cannot|without|false|untrue|incorrect|debunked|myth|hoax|"
    r"denied|denies|deny|refuted|disproved|wrong|fake|nobody|nothing|"
    r"не|нет|ни|никогда|неправда|ложь|миф|неверно|опроверг\w*|"
    r"\w+n['’]t)(?!\w)", re.I)
_NOT_ONLY = re.compile(r"\bnot\s+(?:only|just|merely)\b|\bno\s+(?:longer|later)\b|\bnot\s+least\b", re.I)
_HEDGES = re.compile(
    r"(?<!\w)(?:may|might|could|allegedly|reportedly|rumou?r(?:s|ed)?|claims|claimed|supposedly|unconfirmed|"
    r"if|whether|should|expected|planned|possibly|perhaps|"
    r"возможно|якобы|слухи|слухам|может)(?!\w)", re.I)
_PRERELEASE = re.compile(
    r"(?<![\w-])(?:alpha|beta|release[- ]candidate|pre-?release|preview|nightly|snapshot|rc\s?\d+|dev\d*)(?![\w])"
    r"|\d(?:a|b|rc)\d+\b|\ba\d\b|\bb\d\b", re.I)
_RELEASE_CLAIM = re.compile(r"\b(?:releas\w*|launch\w*|ship(?:s|ped|ping)?|came\s+out|comes\s+out|(?:made\s+)?available|"
                            r"went\s+(?:live|stable)|generally\s+available)\b", re.I)
_CITATION = re.compile(r"Retrieved|Archived from|ISBN|doi:|et al\.|Accessed", re.I)
_SENTENCES = re.compile(r"(?<=[.!?])\s+(?=[A-ZА-ЯЁ0-9\"“(\[])")


# ---------------------------------------------------------------------------- facts in a text
@dataclass
class Facts:
    years: Set[str] = field(default_factory=set)
    months: Set[int] = field(default_factory=set)
    numbers: Set[str] = field(default_factory=set)
    negated: bool = False
    hedged: bool = False


def extract_facts(text: str) -> Facts:
    f = Facts()
    for m in _ISO_DATE.finditer(text):
        f.years.add(m.group(1))
        f.months.add(int(m.group(2)))
    text = _ISO_DATE.sub(" ", text)
    for m in _MONTH_RE.finditer(text):
        word = m.group(1).lower()
        if word == "may" and not re.match(r"\s*\d", text[m.end():]) and not re.search(r"\d\s*$", text[:m.start()]):
            continue  # the modal verb, not the month
        f.months.add(_MONTHS[word])
    for m in _NUMBER.finditer(text):
        raw = m.group(0).replace(",", "").rstrip(".")
        if re.fullmatch(r"(?:19|20)\d\d", raw):
            f.years.add(raw)
        else:
            f.numbers.add(raw)
    scrubbed = _NOT_ONLY.sub(" ", text)
    f.negated = bool(_NEGATIONS.search(scrubbed))
    f.hedged = bool(_HEDGES.search(text))
    return f


def _number_in(n: str, others: Set[str]) -> bool:
    # 3.15 is also found in 3.15.2 (a version prefix); 1,400 and 1400 were already normalised alike.
    return any(o == n or o.startswith(n + ".") or n.startswith(o + ".") for o in others)


# ---------------------------------------------------------------------------- queries
_ENTITY = re.compile(r"\b(?:[A-Z][\w+#.-]*(?:\s+[A-Z][\w+#.-]*)*)")
_LEAD_NEGATION = re.compile(r"\b(?:is|are|was|were|does|do|did|has|have|had|will|can|could|would)\s+(?:not|n['’]t)\b|"
                            r"\b(?:isn|aren|wasn|weren|doesn|don|didn|hasn|haven|hadn|won|can|couldn|wouldn)['’]t\b|"
                            r"\b(?:never|not)\b", re.I)


def build_queries(claim: str) -> List[str]:
    """2-3 search queries: the claim, its entities/numbers/dates, and a contrasting one."""
    claim = " ".join(claim.split())[:MAX_CLAIM]
    queries: List[str] = [claim]
    facts = extract_facts(claim)
    keep: List[str] = []
    for m in _ENTITY.finditer(claim):
        w = m.group(0).strip()
        if w.lower() not in ("the", "a", "an", "is", "it", "in", "on", "was", "this", "that"):
            keep.append(w)
    keep += sorted(facts.numbers) + sorted(facts.years)
    keep += [w for w in re.findall(r"[^\W\d_]+", claim) if w.lower() in _MONTHS and len(w) > 3]
    seen: Set[str] = set()
    uniq = [w for w in keep if not (w.lower() in seen or seen.add(w.lower()))]
    terms = tokenize(claim, query=True)
    core = " ".join(uniq)
    if len(core.split()) < 3:  # too thin: add the claim's remaining key terms
        core = " ".join(dict.fromkeys(core.split() + terms))[:200]
    if core and core.lower() != claim.lower():
        queries.append(core)
    if facts.negated:
        positive = " ".join(_LEAD_NEGATION.sub(" ", claim).split())
        contrast = positive or claim
    else:
        contrast = f"{core or claim} myth OR false OR incorrect OR debunked"
    if contrast.lower() not in {q.lower() for q in queries}:
        queries.append(contrast[:300])
    return queries[:3]


# ---------------------------------------------------------------------------- classification
@dataclass
class Verdict:
    label: str
    reason: str
    sentence: str
    coverage: float


def _units(passage: str) -> List[str]:
    sentences = [s.strip() for s in _SENTENCES.split(" ".join(passage.split())) if s.strip()]
    return sentences + [f"{a} {b}" for a, b in zip(sentences, sentences[1:])]


def classify(claim: str, passage: str) -> Optional[Verdict]:
    """Label one passage against the claim, or None when it does not address the claim at all."""
    q_terms = set(tokenize(claim, query=True))
    if not q_terms:
        return None
    best: Optional[Tuple[float, int, str]] = None
    for unit in _units(passage):
        coverage = len(q_terms & set(tokenize(unit))) / len(q_terms)
        key = (coverage, -len(unit), unit)
        if best is None or key[:2] > best[:2]:
            best = key
    if best is None or best[0] < MIN_COVERAGE:
        return None
    coverage, sentence = best[0], best[2]
    c, p = extract_facts(claim), extract_facts(sentence)
    problems: List[str] = []
    strong = False
    if c.years and p.years and not c.years & p.years:
        problems.append(f"year {'/'.join(sorted(c.years))} in the claim, {'/'.join(sorted(p.years))} in the passage")
        strong = coverage >= 0.6 and len(p.years) == 1  # several years: the passage may be about another event
    if c.months and p.months and not c.months & p.months and not problems:
        problems.append("a different month than the claim")
        strong = coverage >= 0.8 and len(p.months) == 1
    missing = sorted(n for n in c.numbers if not _number_in(n, p.numbers))
    if missing and p.numbers:
        problems.append(f"number {', '.join(missing)} in the claim, {', '.join(sorted(p.numbers))} in the passage")
        strong = strong or coverage >= 0.8
    elif missing and not p.numbers:
        problems.append(f"the passage does not mention {', '.join(missing)}")
    if problems:
        # A date that differs only says something when the passage is about the same thing: a claim's
        # version/quantity missing from the passage (Python 3.12 vs 2.0) means it may be another subject.
        label = CONTRADICTS if strong and not p.hedged and not missing else UNCLEAR
        return Verdict(label, "differs: " + "; ".join(problems), sentence, coverage)
    if c.negated != p.negated:
        if coverage >= 0.6 and not p.hedged:
            how = "the passage negates it" if p.negated else "the passage states it without the claim's negation"
            return Verdict(CONTRADICTS, how, sentence, coverage)
        return Verdict(UNCLEAR, "negation differs, weak overlap", sentence, coverage)
    if p.hedged:
        return Verdict(UNCLEAR, "hedged wording (may, reportedly, claims, ...)", sentence, coverage)
    if coverage >= 0.7 and _RELEASE_CLAIM.search(claim) and not _PRERELEASE.search(claim) and _PRERELEASE.search(sentence):
        # "3.15.0 alpha 1 is out" does not show that 3.15 (the final release) came out.
        return Verdict(UNCLEAR, "the passage is about a pre-release (alpha/beta/rc/preview), not the final release",
                       sentence, coverage)
    if coverage >= 0.7:
        agree = []
        if c.years or c.months or c.numbers:
            agree.append("numbers/dates agree")
        agree.append("same negation" if c.negated else "no negation")
        return Verdict(SUPPORTS, ", ".join(agree), sentence, coverage)
    return Verdict(UNCLEAR, "partial wording overlap", sentence, coverage)


# ---------------------------------------------------------------------------- run
@dataclass
class Evidence:
    index: int
    result: SearchResult
    page: Page
    verdict: Verdict
    passage: str


@dataclass
class VerifyResult:
    claim: str
    queries: List[str]
    outcomes: List[SearchOutcome]
    evidence: List[Evidence]
    read: int
    failures: List[Tuple[SearchResult, str]]
    elapsed: float


def run_verify(rt: Runtime, claim: str, max_sources: int = 5) -> VerifyResult:
    started = time.monotonic()
    claim = " ".join(claim.split())[:MAX_CLAIM]
    if not claim:
        raise ValueError("claim must not be empty")
    max_sources = max(1, min(int(max_sources), 8))
    queries = build_queries(claim)
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        outcomes = [f.result() for f in [pool.submit(rt.search.search, q, "web", "any", 10) for q in queries]]
    merged: List[SearchResult] = []
    for i in range(max((len(o.results) for o in outcomes), default=0)):
        merged += [o.results[i] for o in outcomes if i < len(o.results)]
    candidates = pick_candidates(merged, max_sources + 2, claim)

    pages: Dict[int, Page] = {}
    failures: List[Tuple[SearchResult, str]] = []
    pool = ThreadPoolExecutor(max_workers=min(5, max(1, len(candidates))), thread_name_prefix="fw-verify")
    try:
        futures = {pool.submit(rt.reader.read, c.url, "none", True, rt.config.timeout): (i, c)
                   for i, c in enumerate(candidates)}
        done, pending = wait(list(futures), timeout=max(1.0, READ_DEADLINE - (time.monotonic() - started)))
        for fut in done:
            i, cand = futures[fut]
            try:
                page = fut.result()
                if len(page.text.strip()) < 100:
                    raise FetchError("empty", "no readable text")
                pages[i] = page
            except FetchError as exc:
                failures.append((cand, str(exc)))
            except Exception as exc:  # one broken page must not sink the check
                failures.append((cand, f"internal error: {type(exc).__name__}"))
        for fut in pending:
            fut.cancel()
            failures.append((futures[fut][1], "timed out"))
    finally:
        pool.shutdown(wait=False)

    evidence: List[Evidence] = []
    seen = set()
    for i in sorted(pages)[:max_sources]:
        page, cand = pages[i], candidates[i]
        found: List[Tuple[float, int, Verdict, str]] = []
        for passage in split_passages(page.text[:80000]):
            if passage.lstrip().startswith(("|", "```")) or _CITATION.search(passage):
                continue  # tables, code and reference lists say little about a claim
            v = classify(claim, passage)
            if v:
                rank = {SUPPORTS: 2, CONTRADICTS: 2, UNCLEAR: 0}[v.label]
                found.append((rank + v.coverage, len(found), v, passage))
        found.sort(key=lambda t: (-t[0], t[1]))
        for _score, _pos, v, passage in found[:2]:
            key = (canonical(cand.url), v.sentence)
            if key not in seen:
                seen.add(key)
                evidence.append(Evidence(0, cand, page, v, passage))
    # Citation numbers follow the sources that produced evidence, in rank order.
    numbers: Dict[str, int] = {}
    for e in evidence:
        e.index = numbers.setdefault(canonical(e.result.url), len(numbers) + 1)
    return VerifyResult(claim, queries, outcomes, evidence, len(pages), failures, time.monotonic() - started)


def summarize(res: VerifyResult) -> str:
    """The overall evidence summary. It counts sources, never decides: no 'true' / 'false' / 'confirmed'."""
    by_source: Dict[int, Set[str]] = {}
    for e in res.evidence:
        by_source.setdefault(e.index, set()).add(e.verdict.label)
    mixed = sum(1 for s in by_source.values() if SUPPORTS in s and CONTRADICTS in s)
    sup = sum(1 for s in by_source.values() if SUPPORTS in s and CONTRADICTS not in s)
    con = sum(1 for s in by_source.values() if CONTRADICTS in s and SUPPORTS not in s)
    unc = sum(1 for s in by_source.values() if s == {UNCLEAR})
    if not by_source:
        return (f"Evidence summary: no passage in the {res.read} page(s) read addresses this claim closely enough "
                "to compare. That says nothing about whether it is true; try other wording or read sources yourself.")
    parts = []
    if sup:
        parts.append(f"{sup} source{'s' if sup != 1 else ''} appear{'' if sup != 1 else 's'} to support")
    if con:
        parts.append(f"{con} appear{'' if con != 1 else 's'} to contradict")
    if mixed:
        parts.append(f"{mixed} mixed")
    if unc:
        parts.append(f"{unc} unclear")
    text = f"Evidence summary: {', '.join(parts)} (of {res.read} page(s) read) — read the passages, this is a lexical hint, not a verdict."
    if sup and con:
        text += " The sources disagree: check dates, wording and who the primary source is."
    return text
