import json
import tempfile
import unittest
from pathlib import Path

from vetaal_eval.adapters.ripgrep import extract_terms
from vetaal_eval.questions import QuestionFileError, load_questions, parse_question_set
from vetaal_eval.tokens import TokenCounter

FIX = Path(__file__).parent / "fixtures"


def minimal(**over):
    q = {"id": "a", "type": "symbol", "repo": "r", "query": "Where is `x`?", "expected": [{"path": "src/x.rs"}]}
    q.update(over)
    return {"version": 1, "questions": [q]}


class QuestionFiles(unittest.TestCase):
    def test_toml_and_json_agree(self):
        t = load_questions(FIX / "sample_questions.toml")
        with tempfile.TemporaryDirectory() as d:
            import tomllib
            data = tomllib.loads((FIX / "sample_questions.toml").read_text())
            p = Path(d) / "q.json"
            p.write_text(json.dumps(data))
            j = load_questions(p)
        self.assertEqual(t.questions, j.questions)
        self.assertEqual(len(t.questions), 4)
        self.assertEqual(t.questions[0].expected[0].lines, (6, 13))
        self.assertEqual(t.questions[2].match, "any")

    def test_path_string_shorthand(self):
        qs = parse_question_set(minimal(expected=["./src\\x.rs"]))
        self.assertEqual(qs.questions[0].expected[0].path, "src/x.rs")

    def test_job1_spelling(self):
        """Job 1's SCHEMA.md: `question` for the text, start_line/end_line, top-level match."""
        data = {"version": 1, "status": "draft", "match": "any",
                "repos": {"r": {"url": "https://example.invalid/r", "commit": "abc123"}},
                "questions": [{"id": "s1", "type": "symbol", "repo": "r", "question": "Where is `f`?",
                               "expected": [{"path": "a.rs", "symbol": "f", "start_line": 3, "end_line": 9},
                                            {"path": "b.rs", "start_line": 1, "end_line": 2}]}]}
        qs = parse_question_set(data)
        q = qs.questions[0]
        self.assertEqual((q.query, q.match), ("Where is `f`?", "any"))
        self.assertEqual(q.expected[0].lines, (3, 9))
        self.assertEqual(qs.meta, {"status": "draft"})
        for bad in ({"start_line": 3}, {"start_line": 3, "end_line": 4, "lines": [3, 4]}):
            d = dict(data, questions=[dict(data["questions"][0], expected=[dict({"path": "a.rs"}, **bad)])])
            with self.subTest(bad=bad), self.assertRaises(QuestionFileError):
                parse_question_set(d)
        d = dict(data, questions=[dict(data["questions"][0], query="x")])
        with self.assertRaises(QuestionFileError):
            parse_question_set(d)
        with self.assertRaises(QuestionFileError):
            parse_question_set(dict(data, match="most"))
        self.assertEqual(parse_question_set(dict(data, match="all")).questions[0].match, "all")

    def test_errors(self):
        bad = [
            minimal(type="semantic"),
            minimal(expected=[]),
            minimal(expected=[{"path": "/abs/x.rs"}]),
            minimal(expected=[{"path": "../x.rs"}]),
            minimal(expected=[{"path": "x.rs", "lines": [5, 2]}]),
            minimal(expected=[{"path": "x.rs", "line": 5}]),
            minimal(match="some"),
            minimal(query=" "),
            minimal(extra=1),
            {"version": 2, "questions": [minimal()["questions"][0]]},
            {"version": 1, "questions": []},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(QuestionFileError):
                parse_question_set(data)
        dup = minimal()
        dup["questions"].append(dict(dup["questions"][0]))
        with self.assertRaises(QuestionFileError):
            parse_question_set(dup)


class Tokens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TokenCounter()

    def test_known_counts(self):
        self.assertIn("o200k_base", self.c.name)
        self.assertEqual(self.c.count(""), 0)
        self.assertEqual(self.c.count("hello world"), 2)   # "hello", " world"

    def test_special_token_text_is_plain_text(self):
        self.assertGreater(self.c.count("<|endoftext|>"), 1)


class Terms(unittest.TestCase):
    def test_symbol_question(self):
        t = extract_terms("Where is `PolicyEngine::evaluate` defined?")
        self.assertEqual([(x.text, x.code) for x in t], [("PolicyEngine", True), ("evaluate", True)])
        self.assertEqual(t[0].regex, r"\bPolicyEngine\b")

    def test_keyword_question(self):
        t = extract_terms("Where are auth headers parsed?")
        self.assertEqual([x.text for x in t], ["auth", "header", "pars"])
        self.assertTrue(all(not x.code and x.regex.startswith("(?i:") for x in t))

    def test_identifier_outside_backticks(self):
        t = extract_terms("Who calls parse_auth_header and readConfig?")
        self.assertEqual([(x.text, x.code) for x in t],
                         [("call", False), ("parse_auth_header", True), ("readConfig", True)])

    def test_stemming_keeps_four_chars(self):
        # "uses" is a stop word; "bytes" -> "byte"; "lines" -> "line"; "rss" stays (too short to stem)
        self.assertEqual([x.text for x in extract_terms("bytes lines rss")], ["byte", "line", "rss"])

    def test_nothing_left(self):
        self.assertEqual(extract_terms("where is it?"), [])


if __name__ == "__main__":
    unittest.main()
