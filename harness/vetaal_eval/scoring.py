"""Scoring: matching results to accepted items, Hit@K, Recall@K, reciprocal rank, percentiles.

Definitions (also in README.md):

* A result is one item in a tool's ranked list. Rank counts every item the tool
  returned, so three chunks from one file take ranks 1, 2 and 3.
* A result's lines: its start_line..end_line range (or start_line alone) plus any
  individual lines it lists (grep output). Duplicates count once.
* Hit (the main rule, the owner 2026-12-26): a result is a hit for an accepted item when it
  is in the item's file and either
    (a) at least half of its lines fall inside the item's line range, or
    (b) it contains every line of the item and is 100 lines or shorter.
  A result with no line numbers is never a hit. An accepted item with no line range
  falls back to the old span rules below (only made-up test questions have such items).
* Hit@K for one question: 1 if any of the top K results is a hit for any accepted item.
* Recall@K for one question: the share of accepted items that at least one of the top K
  results is a hit for.
* Reciprocal rank: 1/r for the rank r (1-based, r <= K) of the first hit, else 0.
  MRR is its mean (so it is MRR@K).
* Diagnostics, not the main number: "file" = the result's path equals the item's path;
  "overlap" = the old rule, any line of the result overlaps the item.
* Old span rules (span_match), used only for items with no line range: lines overlap,
  else symbol last-segment equality, else the symbol as a whole word in the result text,
  else a file match when the item has neither lines nor symbol.
* Failed questions: an error, including an error inside a successful response, is
  counted as failed and left out of every mean (never scored 0).
* Percentiles use the nearest-rank method: sort n values, take value number ceil(p/100*n).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .questions import Expected, Question, normalize_path


@dataclass
class Hit:
    path: str
    start_line: int | None = None
    end_line: int | None = None
    lines: tuple[int, ...] = ()          # individual matched lines (e.g. grep output)
    symbol: str | None = None
    text: str = ""


def _last_segment(symbol: str) -> str:
    parts = [p for p in re.split(r"::|[.#/]", symbol) if p]
    last = parts[-1] if parts else symbol
    return last.split("(")[0].strip()


def file_match(hit: Hit, exp: Expected) -> bool:
    return normalize_path(hit.path) == exp.path


def _hit_lines(hit: Hit) -> list[tuple[int, int]]:
    spans = []
    if hit.start_line is not None:
        spans.append((hit.start_line, hit.end_line if hit.end_line is not None else hit.start_line))
    spans.extend((n, n) for n in hit.lines)
    return spans


def span_match(hit: Hit, exp: Expected) -> bool:
    if not file_match(hit, exp):
        return False
    spans = _hit_lines(hit)
    if exp.lines is not None and spans:
        lo, hi = exp.lines
        return any(a <= hi and b >= lo for a, b in spans)
    if exp.symbol is not None and hit.symbol:
        return hit.symbol == exp.symbol or _last_segment(hit.symbol) == _last_segment(exp.symbol)
    if exp.symbol is not None and hit.text:
        word = _last_segment(exp.symbol)
        return bool(word) and re.search(r"(?<![A-Za-z0-9_])" + re.escape(word) + r"(?![A-Za-z0-9_])",
                                        hit.text) is not None
    if exp.symbol is None and exp.lines is None:
        return True
    return False


HIT_MAX_LINES = 100


def hit_line_set(hit: Hit) -> set[int]:
    out: set[int] = set()
    for a, b in _hit_lines(hit):
        out.update(range(a, b + 1))
    return out


def line_hit(hit: Hit, exp: Expected) -> bool:
    """The main hit rule; see the module docstring."""
    if exp.lines is None:
        return span_match(hit, exp)
    if not file_match(hit, exp):
        return False
    lines = hit_line_set(hit)
    if not lines:
        return False
    lo, hi = exp.lines
    inside = sum(1 for n in lines if lo <= n <= hi)
    if 2 * inside >= len(lines):
        return True
    return len(lines) <= HIT_MAX_LINES and all(n in lines for n in range(lo, hi + 1))


def overlap_match(hit: Hit, exp: Expected) -> bool:
    """Diagnostic: the pre-2026-12-26 rule (any overlap)."""
    if exp.lines is None:
        return span_match(hit, exp)
    lo, hi = exp.lines
    return file_match(hit, exp) and any(a <= hi and b >= lo for a, b in _hit_lines(hit))


def items_found(hits: list[Hit], question: Question, k: int, matcher) -> list[bool]:
    top = hits[:k]
    return [any(matcher(h, e) for h in top) for e in question.expected]


def hit_at_k(hits: list[Hit], question: Question, k: int, matcher) -> float:
    return 1.0 if any(items_found(hits, question, k, matcher)) else 0.0


def recall_at_k(hits: list[Hit], question: Question, k: int, matcher, mode: str = "all") -> float:
    """Share of accepted items found in the top k (mode "all"); mode "any" is Hit@k."""
    found = items_found(hits, question, k, matcher)
    if mode == "any":
        return 1.0 if any(found) else 0.0
    return sum(found) / len(found)


def reciprocal_rank(hits: list[Hit], question: Question, k: int, matcher) -> float:
    for rank, h in enumerate(hits[:k], start=1):
        if any(matcher(h, e) for e in question.expected):
            return 1.0 / rank
    return 0.0


def first_hit_rank(hits: list[Hit], question: Question, k: int, matcher) -> int | None:
    rr = reciprocal_rank(hits, question, k, matcher)
    return round(1 / rr) if rr else None


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    if not 0 < p <= 100:
        raise ValueError("p must be in (0, 100]")
    s = sorted(values)
    rank = math.ceil(p / 100 * len(s))
    return s[rank - 1]


@dataclass
class QuestionScore:
    question_id: str
    qtype: str
    hit: float                 # Hit@K, main rule
    recall: float              # Recall@K, main rule
    rr: float                  # reciprocal rank, main rule
    tokens: int
    latencies_ms: list[float] = field(default_factory=list)
    error: str | None = None
    hits_returned: int = 0
    first_rank: int | None = None
    found: list[bool] = field(default_factory=list)   # per accepted item, main rule
    file_hit: float = 0.0
    file_rr: float = 0.0
    file_first_rank: int | None = None
    overlap_hit: float = 0.0


def score_question(question: Question, hits: list[Hit], tokens: int, latencies_ms: list[float],
                   k: int, error: str | None = None) -> QuestionScore:
    if error is not None:
        hits = []
    found = items_found(hits, question, k, line_hit)
    return QuestionScore(
        question_id=question.id, qtype=question.type,
        hit=1.0 if any(found) else 0.0,
        recall=sum(found) / len(found),
        rr=reciprocal_rank(hits, question, k, line_hit),
        tokens=tokens, latencies_ms=list(latencies_ms), error=error, hits_returned=len(hits),
        first_rank=first_hit_rank(hits, question, k, line_hit), found=found,
        file_hit=hit_at_k(hits, question, k, file_match),
        file_rr=reciprocal_rank(hits, question, k, file_match),
        file_first_rank=first_hit_rank(hits, question, k, file_match),
        overlap_hit=hit_at_k(hits, question, k, overlap_match),
    )


def aggregate(scores: list[QuestionScore]) -> dict:
    """Means over answered questions; a failed question (error) is counted, never scored 0.

    Latency percentiles are over every successful call sample.
    """
    n = len(scores)
    if n == 0:
        return {"questions": 0}
    ok = [s for s in scores if s.error is None]
    m = len(ok)

    def mean(vals):
        return sum(vals) / m if m else None

    lat = [x for s in ok for x in s.latencies_ms]
    return {
        "questions": n,
        "answered": m,
        "failed": n - m,
        "errors": n - m,
        "hit_at_k": mean([s.hit for s in ok]),
        "recall_at_k": mean([s.recall for s in ok]),
        "mrr": mean([s.rr for s in ok]),
        "file_hit_at_k": mean([s.file_hit for s in ok]),
        "file_mrr": mean([s.file_rr for s in ok]),
        "overlap_hit_at_k": mean([s.overlap_hit for s in ok]),
        "tokens_mean": mean([s.tokens for s in ok]),
        "tokens_total": sum(s.tokens for s in ok),
        "latency_samples": len(lat),
        "latency_p50_ms": percentile(lat, 50),
        "latency_p95_ms": percentile(lat, 95),
    }


def aggregate_by_type(scores: list[QuestionScore]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for t in ("symbol", "keyword", "conceptual"):
        group = [s for s in scores if s.qtype == t]
        if group:
            out[t] = aggregate(group)
    out["all"] = aggregate(scores)
    return out
