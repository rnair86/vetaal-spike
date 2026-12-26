"""Scoring checked against examples worked out by hand (the working is in each docstring)."""

import unittest

from vetaal_eval.questions import Expected, Question
from vetaal_eval.scoring import (Hit, QuestionScore, aggregate, aggregate_by_type, file_match,
                                 hit_at_k, line_hit, overlap_match, percentile, recall_at_k,
                                 reciprocal_rank, score_question, span_match)


def q(expected, match="all", qtype="symbol", qid="q"):
    return Question(id=qid, type=qtype, repo="r", query="x", expected=tuple(expected), match=match)


E1 = Expected(path="a.rs", lines=(10, 20))
E2 = Expected(path="b.rs", symbol="Foo::bar")
HITS_A = [
    Hit(path="c.rs", start_line=1, end_line=5),            # rank 1: wrong file
    Hit(path="a.rs", start_line=30, end_line=40),          # rank 2: E1's file, wrong lines
    Hit(path="b.rs", symbol="Other::bar"),                 # rank 3: E2's file, last segment "bar" matches
    Hit(path="a.rs", start_line=15, end_line=18),          # rank 4: E1's file and lines
]


class ExampleA(unittest.TestCase):
    """Two accepted items: E1 has lines 10-20; E2 has only a symbol (old span rules apply).

    Main rule, K=10: rank 2 (30-40) has no line inside 10-20 -> miss. Rank 3 is in b.rs and its
      symbol's last segment "bar" equals E2's -> hit for E2. Rank 4 (15-18): 4 of 4 lines inside
      -> hit for E1. Recall 2/2 = 1.0, Hit 1, first hit rank 3 -> RR 1/3.
    File level, K=10: first file match is rank 2 -> RR 1/2.
    K=2: main rule finds nothing -> recall 0, RR 0; file level finds E1 -> 1/2.
    K=3: main rule finds only E2 -> recall 1/2, RR 1/3.
    """

    def test_k10(self):
        qq = q([E1, E2])
        self.assertEqual(recall_at_k(HITS_A, qq, 10, file_match), 1.0)
        self.assertEqual(recall_at_k(HITS_A, qq, 10, line_hit), 1.0)
        self.assertEqual(hit_at_k(HITS_A, qq, 10, line_hit), 1.0)
        self.assertAlmostEqual(reciprocal_rank(HITS_A, qq, 10, file_match), 0.5)
        self.assertAlmostEqual(reciprocal_rank(HITS_A, qq, 10, line_hit), 1 / 3)

    def test_k2(self):
        qq = q([E1, E2])
        self.assertEqual(recall_at_k(HITS_A, qq, 2, file_match), 0.5)
        self.assertEqual(recall_at_k(HITS_A, qq, 2, line_hit), 0.0)
        self.assertAlmostEqual(reciprocal_rank(HITS_A, qq, 2, file_match), 0.5)
        self.assertEqual(reciprocal_rank(HITS_A, qq, 2, line_hit), 0.0)

    def test_k3(self):
        qq = q([E1, E2])
        self.assertEqual(recall_at_k(HITS_A, qq, 3, line_hit), 0.5)
        self.assertAlmostEqual(reciprocal_rank(HITS_A, qq, 3, line_hit), 1 / 3)

    def test_score_question(self):
        s = score_question(q([E1, E2]), HITS_A, tokens=123, latencies_ms=[4.0], k=10)
        self.assertEqual((s.file_first_rank, s.first_rank), (2, 3))
        self.assertEqual((s.hit, s.recall, s.found), (1.0, 1.0, [True, True]))
        self.assertEqual(s.hits_returned, 4)
        self.assertEqual(s.tokens, 123)


class HitRule(unittest.TestCase):
    """The main rule, worked by hand. Accepted item X = a.rs lines 10-20 (11 lines).

    (a) at least half of the result's lines inside X; (b) contains all of X and is <= 100 lines.
    """

    X = Expected(path="a.rs", symbol="f", lines=(10, 20))

    def hit(self, **kw):
        return line_hit(Hit(path=kw.pop("path", "a.rs"), **kw), self.X)

    def test_half_inside(self):
        self.assertTrue(self.hit(start_line=5, end_line=25))    # 21 lines, 11 inside: 22 >= 21
        self.assertTrue(self.hit(start_line=12, end_line=23))   # 12 lines, 9 inside: 18 >= 12
        self.assertTrue(self.hit(start_line=12, end_line=18))   # 7 lines, all inside
        self.assertTrue(self.hit(start_line=12))                # 1 line, inside

    def test_exactly_half_boundary(self):
        self.assertTrue(self.hit(start_line=15, end_line=26))   # 12 lines, 6 inside: 12 >= 12
        self.assertFalse(self.hit(start_line=15, end_line=27))  # 13 lines, 6 inside: 12 < 13

    def test_contains_whole_item(self):
        self.assertTrue(self.hit(start_line=1, end_line=25))    # 25 lines, 11 inside (22 < 25), but contains 10-20
        self.assertTrue(self.hit(start_line=1, end_line=100))   # exactly 100 lines, contains 10-20
        self.assertFalse(self.hit(start_line=1, end_line=101))  # 101 lines: too long, 22 < 101

    def test_partial_overlap_is_not_a_hit(self):
        h = Hit(path="a.rs", start_line=15, end_line=30)        # 16 lines, 6 inside, not whole
        self.assertFalse(line_hit(h, self.X))
        self.assertTrue(overlap_match(h, self.X))               # the old rule would have counted it

    def test_grep_line_lists(self):
        self.assertTrue(self.hit(lines=(3, 12, 15, 40)))        # 2 of 4 inside: 4 >= 4
        self.assertFalse(self.hit(lines=(3, 12, 40)))           # 1 of 3 inside: 2 < 3
        self.assertFalse(self.hit(lines=tuple(range(10, 20)) + tuple(range(30, 41))))
        # 10-19 (10 inside) plus 30-40 (11 outside): 20 < 21, and line 20 is missing so not whole

    def test_duplicates_count_once(self):
        self.assertTrue(self.hit(start_line=12, end_line=13, lines=(12, 13, 50)))  # {12,13,50}: 4 >= 3

    def test_needs_file_and_lines(self):
        self.assertFalse(self.hit(path="b.rs", start_line=12, end_line=18))
        self.assertFalse(self.hit(symbol="f", text="fn f() {}"))  # no line numbers

    def test_each_item_judged_alone(self):
        """X2 = 10-60 and Y2 = 61-110 (51 and 50 lines); result 10-130 is 121 lines.
        For X2: 51 inside, 102 < 121, contains X2 but 121 > 100 -> miss. Y2 likewise (100 < 121).
        Together they would be 101 inside (202 >= 121), but items are not added together."""
        x2 = Expected(path="a.rs", lines=(10, 60))
        y2 = Expected(path="a.rs", lines=(61, 110))
        h = Hit(path="a.rs", start_line=10, end_line=130)
        self.assertFalse(line_hit(h, x2))
        self.assertFalse(line_hit(h, y2))

    def test_hit_and_recall_differ(self):
        """Three accepted items, the top 10 hits two of them: Hit@10 = 1, Recall@10 = 2/3.
        First hit is rank 2 (rank 1 is the right file but only 1 of its 3 lines is inside)."""
        items = [Expected(path="a.rs", lines=(10, 20)), Expected(path="b.rs", lines=(1, 5)),
                 Expected(path="c.rs", lines=(7, 9))]
        hits = [Hit(path="a.rs", lines=(1, 2, 15)), Hit(path="b.rs", start_line=1, end_line=8),
                Hit(path="c.rs", start_line=1, end_line=40)]
        qq = q(items, match="all")
        s = score_question(qq, hits, 0, [], 10)
        # rank 2: b.rs 1-8 is 8 lines, 5 inside: 10 >= 8 -> hit.
        # rank 3: c.rs 1-40 is 40 lines, 3 inside (6 < 40) but contains 7-9 and 40 <= 100 -> hit.
        self.assertEqual(s.found, [False, True, True])
        self.assertEqual((s.hit, round(s.recall, 4), s.rr, s.first_rank), (1.0, round(2 / 3, 4), 0.5, 2))
        self.assertEqual((s.file_hit, s.file_first_rank, s.overlap_hit), (1.0, 1, 1.0))
        # match = "any" in the file no longer changes Recall@10.
        self.assertEqual(score_question(q(items, match="any"), hits, 0, [], 10).recall, s.recall)


class ExampleB(unittest.TestCase):
    """Expected x.go or y.go; hits [z.go, y.go].

    K=10: y.go at rank 2 -> any-mode (Hit) 1, RR 1/2. K=1: nothing -> 0, 0.
    Share mode (Recall) at K=10 is 1/2.
    """

    def test_any(self):
        exp = [Expected(path="x.go"), Expected(path="y.go")]
        hits = [Hit(path="z.go"), Hit(path="y.go")]
        self.assertEqual(recall_at_k(hits, q(exp), 10, file_match, mode="any"), 1.0)
        self.assertEqual(reciprocal_rank(hits, q(exp, "any"), 10, file_match), 0.5)
        self.assertEqual(recall_at_k(hits, q(exp), 1, file_match, mode="any"), 0.0)
        self.assertEqual(reciprocal_rank(hits, q(exp, "any"), 1, file_match), 0.0)
        self.assertEqual(recall_at_k(hits, q(exp), 10, file_match), 0.5)

    def test_rank_counts_every_item(self):
        """Three chunks of one wrong file push the right file to rank 4: RR = 1/4."""
        hits = [Hit(path="w.rs"), Hit(path="w.rs"), Hit(path="w.rs"), Hit(path="y.go")]
        self.assertEqual(reciprocal_rank(hits, q([Expected(path="y.go")]), 10, file_match), 0.25)

    def test_no_hits(self):
        self.assertEqual(recall_at_k([], q([E1]), 10, file_match), 0.0)
        self.assertEqual(reciprocal_rank([], q([E1]), 10, file_match), 0.0)


class SpanRules(unittest.TestCase):
    def test_lines_overlap(self):
        e = Expected(path="a.rs", symbol="f", lines=(10, 20))
        self.assertTrue(span_match(Hit(path="a.rs", start_line=20, end_line=25), e))   # touches line 20
        self.assertFalse(span_match(Hit(path="a.rs", start_line=21, end_line=30), e))  # starts after it
        self.assertTrue(span_match(Hit(path="a.rs", lines=(3, 12)), e))               # grep line 12
        self.assertFalse(span_match(Hit(path="a.rs", lines=(3, 9, 21)), e))
        # Lines win over symbol when both sides have lines.
        self.assertFalse(span_match(Hit(path="a.rs", start_line=40, end_line=50, symbol="f"), e))

    def test_symbol_rule(self):
        e = Expected(path="p.rs", symbol="PolicyEngine::evaluate")
        self.assertTrue(span_match(Hit(path="p.rs", symbol="evaluate"), e))
        self.assertTrue(span_match(Hit(path="p.rs", symbol="PolicyEngine::evaluate"), e))
        self.assertFalse(span_match(Hit(path="p.rs", symbol="evaluate_all"), e))
        self.assertFalse(span_match(Hit(path="q.rs", symbol="evaluate"), e))  # wrong file

    def test_text_rule(self):
        e = Expected(path="p.rs", symbol="PolicyEngine::evaluate")
        self.assertTrue(span_match(Hit(path="p.rs", text="    pub fn evaluate(&self)"), e))
        self.assertFalse(span_match(Hit(path="p.rs", text="fn reevaluate()"), e))
        self.assertFalse(span_match(Hit(path="p.rs"), e))  # nothing to check against

    def test_path_only(self):
        e = Expected(path="src/a.rs")
        self.assertTrue(span_match(Hit(path="./src\\a.rs"), e))
        self.assertTrue(file_match(Hit(path="src/a.rs"), e))
        self.assertFalse(file_match(Hit(path="lib/src/a.rs"), e))


class Percentiles(unittest.TestCase):
    """Nearest rank: sorted 1,3,4,5,7,8,9,10,12,15 (n=10).
    p50 -> ceil(5.0) = 5th -> 7.  p90 -> ceil(9.0) = 9th -> 12.  p95 -> ceil(9.5) = 10th -> 15.
    1..20: p95 -> ceil(19.0) = 19th -> 19; p50 -> 10th -> 10.
    """

    def test_ten(self):
        v = [12, 3, 7, 5, 9, 1, 15, 4, 8, 10]
        self.assertEqual(percentile(v, 50), 7)
        self.assertEqual(percentile(v, 90), 12)
        self.assertEqual(percentile(v, 95), 15)

    def test_twenty(self):
        v = list(range(1, 21))
        self.assertEqual(percentile(v, 95), 19)
        self.assertEqual(percentile(v, 50), 10)

    def test_edges(self):
        self.assertEqual(percentile([42], 50), 42)
        self.assertEqual(percentile([42], 95), 42)
        self.assertIsNone(percentile([], 50))
        with self.assertRaises(ValueError):
            percentile([1], 0)


class Aggregation(unittest.TestCase):
    """q1 symbol: hit 1, recall 1.0, RR 1, 100 tokens, latencies 10, 20.
    q2 symbol: hit 1, recall 0.5, RR 0.5, 300 tokens, latency 30.
    q3 conceptual: failed (error), latency 99 excluded, and left out of every mean.

    symbol: Hit 1.0, Recall (1+0.5)/2 = 0.75, MRR 0.75, tokens mean 200, total 400,
            latencies [10,20,30]: p50 = 2nd = 20, p95 = 3rd = 30.
    all:    3 questions, 2 answered, 1 failed; Hit 1.0, Recall 0.75, MRR 0.75 (over q1, q2),
            tokens mean 200, 3 latency samples, p95 = 30.
    conceptual: 1 question, 0 answered -> every mean is None.
    """

    def setUp(self):
        self.scores = [
            QuestionScore("q1", "symbol", 1.0, 1.0, 1.0, 100, [10, 20]),
            QuestionScore("q2", "symbol", 1.0, 0.5, 0.5, 300, [30]),
            QuestionScore("q3", "conceptual", 0.0, 0.0, 0.0, 0, [99], error="boom"),
        ]

    def test_by_type(self):
        a = aggregate_by_type(self.scores)
        s = a["symbol"]
        self.assertEqual((s["hit_at_k"], s["recall_at_k"], s["mrr"]), (1.0, 0.75, 0.75))
        self.assertEqual((s["tokens_mean"], s["tokens_total"]), (200, 400))
        self.assertEqual((s["latency_p50_ms"], s["latency_p95_ms"]), (20, 30))
        al = a["all"]
        self.assertEqual((al["questions"], al["answered"], al["failed"]), (3, 2, 1))
        self.assertEqual((al["hit_at_k"], al["recall_at_k"], al["mrr"]), (1.0, 0.75, 0.75))
        self.assertEqual(al["tokens_mean"], 200)
        self.assertEqual((al["latency_samples"], al["latency_p95_ms"]), (3, 30))
        c = a["conceptual"]
        self.assertEqual((c["answered"], c["failed"]), (0, 1))
        self.assertIsNone(c["hit_at_k"])
        self.assertIsNone(c["latency_p50_ms"])
        self.assertNotIn("keyword", a)

    def test_error_scores_zero(self):
        s = score_question(q([E1]), [Hit(path="a.rs", start_line=12)], 0, [], 10, error="timeout")
        self.assertEqual((s.hit, s.recall, s.rr, s.file_hit, s.hits_returned), (0.0, 0.0, 0.0, 0.0, 0))

    def test_empty(self):
        self.assertEqual(aggregate([]), {"questions": 0})


if __name__ == "__main__":
    unittest.main()
