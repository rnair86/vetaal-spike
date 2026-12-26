"""End to end: the ripgrep baseline, the MCP stdio adapter and the command adapter,
run through the real runner on tests/fixtures (made-up sample questions)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from vetaal_eval.__main__ import main
from vetaal_eval.questions import load_questions
from vetaal_eval.runner import run

FIX = Path(__file__).parent / "fixtures"
QUESTIONS = FIX / "sample_questions.toml"


def by_id(result):
    return {q["question_id"]: q for q in result["questions"]}


class RipgrepEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "rg"
        # The original file-grouped baseline, kept as a diagnostic mode.
        run(load_questions(QUESTIONS), "ripgrep-grouped", {"adapter": "ripgrep", "mode": "grouped"}, {},
            cls.out, repeat=3, warmup=1, quiet=True)
        cls.result = json.loads((cls.out / "results.json").read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_outputs_written(self):
        for name in ("results.json", "summary.md", "per_question.csv"):
            self.assertTrue((self.out / name).exists(), name)
        self.assertEqual(len(list((self.out / "raw").glob("*.json"))), 4)
        self.assertIn("o200k_base", self.result["token_counter"])
        self.assertEqual(self.result["repos"]["sample"]["commit_check"], "not-git")

    def test_ranking_worked_by_hand(self):
        """sym-1: policy.rs and main.rs both contain both code terms; policy.rs has 4 matches
        (lines 1, 5, 6, 16), main.rs 2 -> policy.rs first.
        sym-2: only tools/report.py contains render_report.
        kw-1: handler.go and auth.rs both match all three prose terms with 8 matches each,
        so the path breaks the tie ("server/..." < "src/..."); main.rs matches two terms.
        con-1: no file contains "stop", "two" or "session" -> nothing returned."""
        q = by_id(self.result)
        self.assertEqual(q["sample-sym-1"]["top_k_paths"], ["src/policy.rs", "src/main.rs"])
        self.assertEqual(q["sample-sym-2"]["top_k_paths"], ["tools/report.py"])
        self.assertEqual(q["sample-kw-1"]["top_k_paths"], ["server/handler.go", "src/auth.rs", "src/main.rs"])
        self.assertEqual(q["sample-con-1"]["top_k_paths"], [])
        # Hit rule: policy.rs is returned as its matched lines 1, 5, 6, 16. Only line 6 is inside
        # 6-13 (1 of 4 < half), and 4 lines cannot contain the 8-line item -> not a hit.
        # main.rs has no line inside 6-13 of policy.rs (wrong file) -> no hit in the top 10.
        self.assertIsNone(q["sample-sym-1"]["first_rank"])
        self.assertEqual(q["sample-sym-1"]["file_first_rank"], 1)
        self.assertEqual(q["sample-sym-1"]["overlap_hit"], 1.0)    # the old any-overlap rule

    def test_summary_numbers(self):
        s = self.result["summary"]
        self.assertEqual(s["symbol"]["file_hit_at_k"], 1.0)
        self.assertEqual(s["keyword"]["file_mrr"], 1.0)
        self.assertEqual(s["conceptual"]["file_hit_at_k"], 0.0)
        self.assertEqual(s["all"]["file_hit_at_k"], 0.75)
        self.assertEqual(s["all"]["latency_samples"], 12)  # 4 questions x 3 measured repeats
        self.assertIsNotNone(s["all"]["latency_p95_ms"])

    def test_tokens_are_the_returned_text(self):
        q = by_id(self.result)
        raw = json.loads((self.out / "raw" / "sample-kw-1.json").read_text())
        self.assertTrue(raw["returned_text"].startswith("server/handler.go:5:"))
        self.assertGreater(q["sample-kw-1"]["tokens"], 0)
        self.assertEqual(q["sample-kw-1"]["tokens"], q["sample-kw-1"]["extras"]["full_output_tokens"])
        self.assertEqual(q["sample-con-1"]["tokens"], 0)

    def test_output_limits(self):
        qs = load_questions(QUESTIONS)
        with tempfile.TemporaryDirectory() as d:
            r = run(qs, "rg-small", {"adapter": "ripgrep", "mode": "grouped", "max_files": 1,
                                     "max_lines_per_file": 1}, {},
                    Path(d), types={"keyword"}, quiet=True)
        q = r["questions"][0]
        self.assertEqual(q["top_k_paths"], ["server/handler.go"])
        self.assertLess(q["tokens"], q["extras"]["full_output_tokens"])


class RipgrepModes(unittest.TestCase):
    """Windows (main baseline) and lines modes on the sample repo, worked by hand.

    kw-1 "Where are auth headers parsed?" -> prose terms auth, header, pars (from "parsed").
    Distinct terms per matching line: handler.go 5 and 6, auth.rs 2, main.rs 7 have all 3;
    auth.rs 1 has 2 (Auth in Authorization, header); auth.rs 7 and 8 and main.rs 1 have 1.
    Accepted items, extended over attached docs: auth.rs 1-5, handler.go 5-8.
    """

    def run_mode(self, mode):
        with tempfile.TemporaryDirectory() as d:
            return run(load_questions(QUESTIONS), f"rg-{mode}", {"adapter": "ripgrep", "mode": mode}, {},
                       Path(d), quiet=True)

    def test_windows(self):
        """sym-1: definition search for `evaluate` finds only policy.rs:6; window 1-18 (clipped to
        the file) contains all of 6-13 and is 18 lines <= 100 -> hit at rank 1.
        kw-1: one merged window per file (each file is shorter than 21 lines): handler.go 1-8 and
        auth.rs 1-9 both have 8 matches and 3 terms, path breaks the tie; main.rs 1-9 has 5.
        handler.go 1-8: 4 of 8 lines inside 5-8 -> hit at rank 1. auth.rs 1-9: 5 of 9 inside 1-5
        -> hit. Recall 2/2."""
        q = by_id(self.run_mode("windows"))
        self.assertEqual(q["sample-sym-1"]["top_k_paths"], ["src/policy.rs"])
        self.assertEqual(q["sample-sym-1"]["first_rank"], 1)
        self.assertEqual(q["sample-sym-1"]["extras"]["strategy"], "definition")
        self.assertEqual(q["sample-kw-1"]["top_k_paths"], ["server/handler.go", "src/auth.rs", "src/main.rs"])
        self.assertEqual((q["sample-kw-1"]["first_rank"], q["sample-kw-1"]["recall"]), (1, 1.0))
        self.assertEqual(q["sample-con-1"]["top_k_paths"], [])

    def test_lines(self):
        """kw-1 order: 3-term lines by path then line (handler.go 5, 6; auth.rs 2; main.rs 7),
        then auth.rs 1 (2 terms), then the 1-term lines auth.rs 7, 8 and main.rs 1 (`mod auth;`). Rank 1 (handler.go 5) is inside 5-8."""
        with tempfile.TemporaryDirectory() as d:
            run(load_questions(QUESTIONS), "rg-lines", {"adapter": "ripgrep", "mode": "lines"}, {},
                Path(d), quiet=True)
            raw = json.loads((Path(d) / "raw" / "sample-kw-1.json").read_text())
            sym = json.loads((Path(d) / "raw" / "sample-sym-1.json").read_text())
        order = [(h["path"], h["start_line"]) for h in raw["hits"]]
        self.assertEqual(order, [("server/handler.go", 5), ("server/handler.go", 6), ("src/auth.rs", 2),
                                 ("src/main.rs", 7), ("src/auth.rs", 1), ("src/auth.rs", 7), ("src/auth.rs", 8),
                                 ("src/main.rs", 1)])
        self.assertEqual([(h["path"], h["start_line"]) for h in sym["hits"]], [("src/policy.rs", 6)])

    def test_cli_default_is_windows(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(main(["run", "--questions", str(QUESTIONS), "--out", d, "--quiet"]), 0)
            r = json.loads((Path(d) / "results.json").read_text())
        self.assertEqual((r["tool"]["mode"], r["tool"]["context_lines"]), ("windows", 20))


class MergeRuns(unittest.TestCase):
    def test_merge_equals_one_run(self):
        """Symbol questions in one run and the rest in another, merged, give the same summary
        (latency aside) as one run over all questions."""
        from vetaal_eval.runner import merge
        qs = load_questions(QUESTIONS)
        cfg = {"adapter": "ripgrep", "mode": "windows"}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            run(qs, "a", cfg, {}, d / "a", types={"symbol"}, quiet=True)
            run(qs, "b", cfg, {}, d / "b", types={"keyword", "conceptual"}, quiet=True)
            full = run(qs, "full", cfg, {}, d / "full", quiet=True)
            m = merge([d / "a" / "results.json", d / "b" / "results.json"], d / "m", "merged")
        keys = ("questions", "answered", "hit_at_k", "recall_at_k", "mrr", "tokens_total")
        for t in ("symbol", "keyword", "conceptual", "all"):
            self.assertEqual({k: m["summary"][t][k] for k in keys}, {k: full["summary"][t][k] for k in keys})
        self.assertEqual(m["tool"]["name"], "merged")


class EmbeddedErrors(unittest.TestCase):
    def test_error_field_marks_failed(self):
        """A successful response whose status says error is a failed question, left out of the means."""
        script = "import json; print(json.dumps({'status': 'error: 403 Forbidden', 'matches': []}))"
        cfg = {"adapter": "command", "command": [sys.executable, "-I", "-c", script],
               "result": {"format": "json", "items": "matches", "error_field": "status",
                          "error_ok_values": ["ready"]}}
        with tempfile.TemporaryDirectory() as d:
            r = run(load_questions(QUESTIONS), "err", cfg, {}, Path(d), types={"keyword"}, quiet=True)
        a = r["summary"]["all"]
        self.assertEqual((a["failed"], a["answered"]), (1, 0))
        self.assertIsNone(a["hit_at_k"])
        self.assertIn("error inside a successful response", r["questions"][0]["error"])

    def test_error_regex(self):
        from vetaal_eval.adapters.base import embedded_error
        m = {"error_regex": r"^Error (initializing|embedding)"}
        self.assertIsNotNone(embedded_error("Error initializing embedding service: x", None, m))
        self.assertIsNone(embedded_error('[{"path": "a.rs"}]', None, m))
        self.assertIsNone(embedded_error('{"status": "ready"}', None, {"error_field": "status",
                                                                       "error_ok_values": ["ready"]}))


class McpEndToEnd(unittest.TestCase):
    def config(self):
        return {
            "adapter": "mcp_stdio",
            "command": [sys.executable, "-I", str(FIX / "fake_mcp_server.py")],
            "tool": "search",
            "arguments": {"query": "{query}", "projectPath": "{repo_path}", "topK": "{k}"},
            "startup_timeout_s": 20, "call_timeout_s": 20,
            "result": {"format": "json", "items": "chunks", "path": "rel_path", "symbol": "symbol_name"},
        }

    def test_run(self):
        qs = load_questions(QUESTIONS)
        with tempfile.TemporaryDirectory() as d:
            r = run(qs, "fake", self.config(), {}, Path(d), repeat=2, quiet=True)
            log = (Path(d) / "mcp-sample.stderr.log").read_text()
            raw = json.loads((Path(d) / "raw" / "sample-sym-1.json").read_text())
        q = by_id(r)
        # Canned answer for "evaluate": main.rs (5-9) then policy.rs (6-13) -> rank 2 at both levels.
        self.assertEqual(q["sample-sym-1"]["file_first_rank"], 2)
        self.assertEqual(q["sample-sym-1"]["first_rank"], 2)         # 6-13 is the whole item
        # Canned answer for "headers": auth.rs 2-5, which is one of the two accepted answers.
        self.assertEqual(q["sample-kw-1"]["first_rank"], 1)
        self.assertIsNone(q["sample-con-1"]["file_first_rank"])
        payload = json.loads(raw["returned_text"])
        self.assertEqual(payload["topK"], 10)                       # "{k}" became a number
        self.assertTrue(payload["roots"][0]["uri"].startswith("file://"))  # roots/list was answered
        self.assertEqual(r["tool"]["sessions"]["sample"]["server_info"]["name"], "fake-search")
        self.assertIn("fake server starting", log)
        self.assertEqual(r["summary"]["all"]["latency_samples"], 8)

    def test_errors_and_restart(self):
        from vetaal_eval.adapters import Context
        from vetaal_eval.adapters.mcp_stdio import McpStdioAdapter
        from vetaal_eval.questions import Question, Expected
        repo = str(FIX / "sample_repo")

        def ctx(query):
            qq = Question(id="x", type="symbol", repo="sample", query=query, expected=(Expected("a"),))
            return Context(qq, "sample", repo, 10)

        with tempfile.TemporaryDirectory() as d:
            a = McpStdioAdapter(self.config(), Path(d))
            try:
                r = a.search(ctx("please fail"))
                self.assertIn("isError", r.error)
                r = a.search(ctx("crash now"))
                self.assertIn("exited", r.error)
                r = a.search(ctx("evaluate"))                         # a fresh server is started
                self.assertIsNone(r.error)
                self.assertEqual([h.path for h in r.hits], ["src/main.rs", "src/policy.rs"])
            finally:
                a.close()

    def test_missing_server(self):
        cfg = self.config()
        cfg["command"] = ["/nonexistent/server"]
        qs = load_questions(QUESTIONS)
        with tempfile.TemporaryDirectory() as d:
            r = run(qs, "missing", cfg, {}, Path(d), types={"symbol"}, quiet=True)
        self.assertEqual(r["summary"]["all"]["errors"], 2)
        self.assertIn("could not start", r["questions"][0]["error"])


class CommandEndToEnd(unittest.TestCase):
    def test_grep_style_output(self):
        script = ("import sys; q=sys.argv[1]; "
                  "print('src/auth.rs:2:pub fn parse_auth_header') if 'auth' in q else None; "
                  "print('src/auth.rs:7:pub fn header_names') if 'auth' in q else None; "
                  "print('src/main.rs:7:let token') if 'auth' in q else None")
        cfg = {"adapter": "command", "command": [sys.executable, "-I", "-c", script, "{query}"],
               "result": {"format": "regex", "pattern": r"^(?P<path>[^:]+):(?P<line>\d+):"}}
        qs = load_questions(QUESTIONS)
        with tempfile.TemporaryDirectory() as d:
            r = run(qs, "cmd", cfg, {}, Path(d), types={"keyword"}, quiet=True)
        q = r["questions"][0]
        self.assertEqual(q["top_k_paths"], ["src/auth.rs", "src/main.rs"])  # two auth.rs lines merge
        self.assertEqual(q["first_rank"], 1)    # auth.rs lines {2, 7}: 1 of 2 inside 2-5 is half -> hit


class CommitCheck(unittest.TestCase):
    def test_mismatch_stops_the_run(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "repo"
            repo.mkdir()
            (repo / "a.rs").write_text("fn alpha_beta() {}\n")
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qam", "x", "--allow-empty"], check=True)
            subprocess.run(["git", "-C", str(repo), "add", "a.rs"], check=True)
            subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "y"], check=True)
            qf = Path(d) / "q.json"
            qf.write_text(json.dumps({"version": 1, "repos": {"r": {"commit": "deadbeef"}},
                                      "questions": [{"id": "a", "type": "symbol", "repo": "r",
                                                     "query": "`alpha_beta`", "expected": ["a.rs"]}]}))
            qs = load_questions(qf)
            with self.assertRaises(SystemExit):
                run(qs, "rg", {"adapter": "ripgrep"}, {"r": str(repo)}, Path(d) / "o", quiet=True)
            r = run(qs, "rg", {"adapter": "ripgrep"}, {"r": str(repo)}, Path(d) / "o",
                    allow_mismatch=True, quiet=True)
        self.assertEqual(r["repos"]["r"]["commit_check"], "mismatch")
        self.assertEqual(r["questions"][0]["file_first_rank"], 1)


if __name__ == "__main__":
    unittest.main()
