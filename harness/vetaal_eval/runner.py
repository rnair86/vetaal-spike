"""Runs one tool over a question set and writes results.json, summary.md, per_question.csv
and raw/<question id>.json (what the tool returned, as scored)."""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import platform
import re
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .adapters import AdapterError, Context, make_adapter
from .docspan import extend_questions
from .questions import QuestionSet
from .scoring import aggregate_by_type, score_question
from .tokens import TokenCounter


def hardware_info() -> dict:
    info = {"platform": platform.platform(), "machine": platform.machine(),
            "python": platform.python_version(), "logical_cpus": os.cpu_count()}
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                info["cpu"] = line.split(":", 1)[1].strip()
                break
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                info["memory_kib"] = int(line.split()[1])
                break
    except OSError:
        if platform.system() == "Darwin":
            out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True)
            info["cpu"] = out.stdout.strip() or platform.processor()
        else:
            info["cpu"] = platform.processor()
    return info


def check_commit(path: str, commit: str | None) -> tuple[str | None, str]:
    """Returns (HEAD sha or None, status) where status is ok / mismatch / not-git / no-commit."""
    try:
        out = subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None, "not-git"
    if out.returncode != 0:
        return None, "not-git"
    head = out.stdout.strip()
    if not commit:
        return head, "no-commit"
    return head, "ok" if head.startswith(commit.lower()) else "mismatch"


def resolve_repos(qs: QuestionSet, overrides: dict[str, str], allow_mismatch: bool) -> dict[str, dict]:
    base = Path(qs.source).parent if qs.source else Path.cwd()
    needed = sorted({q.repo for q in qs.questions})
    out = {}
    for name in needed:
        repo = qs.repos[name]
        path = overrides.get(name) or repo.path
        if not path:
            raise SystemExit(f"no path for repo {name!r}: pass --repo {name}=/path/to/checkout")
        p = Path(path)
        if not p.is_absolute():
            p = (Path.cwd() / p) if name in overrides else (base / p)
        p = p.resolve()
        if not p.is_dir():
            raise SystemExit(f"repo {name!r}: {p} is not a directory")
        head, status = check_commit(str(p), repo.commit)
        if status == "mismatch" and not allow_mismatch:
            raise SystemExit(f"repo {name!r} is at {head}, but the questions expect {repo.commit}. "
                             f"Check out that commit, or pass --allow-commit-mismatch.")
        out[name] = {"path": str(p), "expected_commit": repo.commit, "head": head, "commit_check": status}
    return out


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:120]


def run(qs: QuestionSet, tool_name: str, tool_config: dict, repo_overrides: dict[str, str],
        out_dir: Path, k: int = 10, repeat: int = 1, warmup: int = 0,
        allow_mismatch: bool = False, types: set[str] | None = None, quiet: bool = False,
        extend_docs: bool = True, only_repos: set[str] | None = None) -> dict:
    questions = [q for q in qs.questions if (not types or q.type in types)
                 and (not only_repos or q.repo in only_repos)]
    if not questions:
        raise SystemExit("no questions selected")
    repos = resolve_repos(QuestionSet(qs.repos, questions, qs.source), repo_overrides, allow_mismatch)
    doc_log: list[dict] = []
    if extend_docs:
        questions, doc_log = extend_questions(questions, {n: r["path"] for n, r in repos.items()})
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "raw").mkdir(exist_ok=True)
    counter = TokenCounter()
    adapter = make_adapter(tool_config, out_dir)
    started = dt.datetime.now(dt.timezone.utc)
    scores, per_q = [], []
    try:
        for q in questions:
            ctx = Context(question=q, repo_name=q.repo, repo_path=repos[q.repo]["path"], k=k)
            for _ in range(warmup):
                adapter.search(ctx)
            first = None
            lat = []
            nondeterministic = False
            for _ in range(repeat):
                t0 = time.perf_counter()
                resp = adapter.search(ctx)
                lat.append((time.perf_counter() - t0) * 1000)
                if first is None:
                    first = resp
                elif [h.path for h in resp.hits[:k]] != [h.path for h in first.hits[:k]]:
                    nondeterministic = True
            assert first is not None
            tokens = counter.count(first.returned_text)
            extras = dict(first.extras)
            if "full_output" in extras:
                extras["full_output_tokens"] = counter.count(extras.pop("full_output"))
            s = score_question(q, first.hits, tokens, lat if first.error is None else [], k, first.error)
            scores.append(s)
            rec = asdict(s)
            rec.update({"repo": q.repo, "query": q.query, "match": q.match,
                        "nondeterministic_top_k": nondeterministic, "extras": extras,
                        "top_k_paths": [h.path for h in first.hits[:k]]})
            per_q.append(rec)
            raw = {"question": asdict(q), "error": first.error, "returned_text": first.returned_text,
                   "hits": [asdict(h) for h in first.hits], "extras": extras, "latencies_ms": lat}
            (out_dir / "raw" / f"{_safe_name(q.id)}.json").write_text(
                json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
            if not quiet:
                status = f"error: {first.error}" if first.error else \
                    f"hit rank {s.first_rank or '-'}, file rank {s.file_first_rank or '-'}"
                print(f"  {q.id:<20} {q.type:<10} {status}; {tokens} tokens; {lat[0]:.1f} ms", flush=True)
    finally:
        description = adapter.describe()
        adapter.close()

    summary = aggregate_by_type(scores)
    result = {
        "harness": {"name": "vetaal-eval", "version": __version__},
        "started_utc": started.isoformat(timespec="seconds"),
        "tool": {"name": tool_name, **description},
        "token_counter": counter.name,
        "k": k, "repeat": repeat, "warmup": warmup,
        "accepted_ranges_extended_over_docs": extend_docs,
        "extended_ranges": doc_log,
        "questions_file": qs.source,
        "repos": repos,
        "hardware": hardware_info(),
        "summary": summary,
        "questions": per_q,
    }
    (out_dir / "results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_csv(out_dir / "per_question.csv", per_q)
    (out_dir / "summary.md").write_text(render_summary(result), encoding="utf-8")
    return result


def _write_csv(path: Path, rows: list[dict]) -> None:
    cols = ["question_id", "qtype", "repo", "hit", "recall", "rr", "first_rank", "file_hit",
            "file_first_rank", "overlap_hit", "tokens", "hits_returned", "latency_ms_first", "error"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            row = dict(r)
            row["latency_ms_first"] = round(r["latencies_ms"][0], 3) if r["latencies_ms"] else ""
            w.writerow(["" if row.get(c) is None else row.get(c) for c in cols])


def _fmt(v, kind: str) -> str:
    if v is None:
        return "n/a"
    if kind == "pct":
        return f"{v * 100:.1f}%"
    if kind == "rr":
        return f"{v:.3f}"
    if kind == "ms":
        return f"{v:.1f}"
    if kind == "num":
        return f"{v:,.0f}"
    return str(v)


def render_summary(r: dict) -> str:
    hw = r["hardware"]
    k = r["k"]
    lines = [
        f"# vetaal-eval results: {r['tool']['name']}",
        "",
        f"- Run started (UTC): {r['started_utc']}",
        f"- Harness: vetaal-eval {r['harness']['version']}; questions: `{r['questions_file']}`",
        f"- Tool: `{json.dumps({k2: v for k2, v in r['tool'].items() if k2 != 'sessions'}, ensure_ascii=False)}`",
        f"- Token counter: {r['token_counter']}",
        f"- K = {k}; repeats per question = {r['repeat']}; warm-up calls = {r['warmup']}",
        f"- Hardware: {hw.get('cpu', '?')}, {hw.get('logical_cpus')} logical CPUs, "
        f"{(hw.get('memory_kib') or 0) / 1048576:.1f} GiB RAM, {hw.get('platform')}, Python {hw.get('python')}",
    ]
    for name, rp in r["repos"].items():
        lines.append(f"- Repo `{name}`: {rp['path']} (expected {rp['expected_commit'] or 'any'}, "
                     f"HEAD {rp['head'] or 'n/a'}, check: {rp['commit_check']})")
    lines += ["", "## By question type", "",
              f"Main number: Hit@{k}. A result is a hit if at least half its lines fall inside an "
              "accepted item, or it contains the whole item and is 100 lines or shorter. "
              f"Recall@{k} is the share of accepted items found. File Hit@{k} and Overlap Hit@{k} "
              "(any overlapping line) are diagnostics only. Failed questions (errors, including errors "
              "inside a successful response) are counted and left out of the means.", "",
              f"| Type | Questions | Failed | Hit@{k} | Recall@{k} | MRR | File Hit@{k} | Overlap Hit@{k} "
              f"| Tokens mean | Tokens total | p50 ms | p95 ms |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t, a in r["summary"].items():
        if not a.get("questions"):
            continue
        lines.append(f"| {t} | {a['questions']} | {a['failed']} | {_fmt(a['hit_at_k'], 'pct')} | "
                     f"{_fmt(a['recall_at_k'], 'pct')} | {_fmt(a['mrr'], 'rr')} | "
                     f"{_fmt(a['file_hit_at_k'], 'pct')} | {_fmt(a['overlap_hit_at_k'], 'pct')} | "
                     f"{_fmt(a['tokens_mean'], 'num')} | "
                     f"{_fmt(a['tokens_total'], 'num')} | {_fmt(a['latency_p50_ms'], 'ms')} | "
                     f"{_fmt(a['latency_p95_ms'], 'ms')} |")
    lines += ["", "Latency percentiles are nearest-rank over every measured call; with few samples, "
              "p95 is close to or equal to the maximum.", "", "## Per question", "",
              "| Id | Type | Hit rank | Items found | File rank | Overlap | Tokens | First call ms | Note |",
              "|---|---|---|---|---|---|---|---|---|"]
    for q in r["questions"]:
        note = q["error"] or ""
        if q.get("nondeterministic_top_k"):
            note = (note + "; " if note else "") + "top-K changed between repeats"
        ft = q["extras"].get("full_output_tokens")
        if ft is not None:
            note = (note + "; " if note else "") + f"unlimited rg output: {ft:,} tokens"
        lat0 = q["latencies_ms"][0] if q["latencies_ms"] else None
        found = f"{sum(q['found'])}/{len(q['found'])}" if q.get("found") else "0"
        lines.append(f"| {q['question_id']} | {q['qtype']} | {q['first_rank'] or '-'} | {found} | "
                     f"{q['file_first_rank'] or '-'} | {'yes' if q['overlap_hit'] else 'no'} | "
                     f"{q['tokens']:,} | {_fmt(lat0, 'ms')} | {note.replace('|', '/')} |")
    lines.append("")
    return "\n".join(lines)


def merge(result_files: list[Path], out_dir: Path, tool_name: str | None = None) -> dict:
    """Combine results.json files from runs over different questions (e.g. one per repo).

    Per-question records are kept as they are; the summary is recomputed from them.
    """
    from .scoring import QuestionScore
    parts = [json.loads(Path(f).read_text(encoding="utf-8")) for f in result_files]
    if not parts:
        raise SystemExit("nothing to merge")
    fields = set(QuestionScore.__dataclass_fields__)
    per_q, scores, seen = [], [], set()
    for part in parts:
        for rec in part["questions"]:
            if rec["question_id"] in seen:
                raise SystemExit(f"question {rec['question_id']} appears in more than one file")
            seen.add(rec["question_id"])
            per_q.append(rec)
            scores.append(QuestionScore(**{k: v for k, v in rec.items() if k in fields}))
    first = parts[0]
    result = dict(first)
    result.update({
        "tool": dict(first["tool"], name=tool_name or first["tool"]["name"]),
        "merged_from": [str(f) for f in result_files],
        "started_utc": min(p["started_utc"] for p in parts),
        "repos": {k: v for p in parts for k, v in p["repos"].items()},
        "extended_ranges": [e for p in parts for e in p.get("extended_ranges", [])],
        "hardware_by_part": [p["hardware"] for p in parts],
        "summary": aggregate_by_type(scores),
        "questions": per_q,
    })
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_csv(out_dir / "per_question.csv", per_q)
    (out_dir / "summary.md").write_text(render_summary(result), encoding="utf-8")
    return result
