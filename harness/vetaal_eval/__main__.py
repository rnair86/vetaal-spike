"""Command line: python -m vetaal_eval {run,validate,terms} ..."""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

from .questions import QuestionFileError, load_questions


def _parse_repo_args(values: list[str]) -> dict[str, str]:
    out = {}
    for v in values or []:
        if "=" not in v:
            raise SystemExit(f"--repo expects name=path, got {v!r}")
        name, path = v.split("=", 1)
        out[name.strip()] = path.strip()
    return out


def _load_tool(args) -> tuple[str, dict]:
    if args.tools:
        cfg = tomllib.loads(Path(args.tools).read_text(encoding="utf-8"))
        tools = cfg.get("tools", {})
        name = args.tool or (next(iter(tools)) if len(tools) == 1 else None)
        if not name or name not in tools:
            raise SystemExit(f"pick a tool with --tool; {args.tools} defines {sorted(tools)}")
        return name, dict(tools[name])
    if args.tool not in (None, "ripgrep"):
        raise SystemExit("without --tools, only the built-in 'ripgrep' tool is available")
    return "ripgrep", {"adapter": "ripgrep"}  # windows mode, the main baseline


def _f(v) -> str:
    return "n/a" if v is None else f"{v:.3f}"


def cmd_run(args) -> int:
    from .runner import run
    qs = load_questions(args.questions)
    name, cfg = _load_tool(args)
    out = Path(args.out) if args.out else Path("results") / name
    types = set(args.types.split(",")) if args.types else None
    print(f"Running {name} on {len(qs.questions)} questions -> {out}")
    result = run(qs, name, cfg, _parse_repo_args(args.repo), out, k=args.k, repeat=args.repeat,
                 warmup=args.warmup, allow_mismatch=args.allow_commit_mismatch, types=types,
                 quiet=args.quiet, extend_docs=not args.no_doc_extension,
                 only_repos=set(args.only_repo) if args.only_repo else None)
    a = result["summary"]["all"]
    print(f"Done: Hit@{args.k} {_f(a['hit_at_k'])}, Recall@{args.k} {_f(a['recall_at_k'])}, MRR {_f(a['mrr'])}, "
          f"failed {a['failed']}. See {out / 'summary.md'}")
    return 0


def cmd_merge(args) -> int:
    from .runner import merge
    r = merge([Path(f) for f in args.results], Path(args.out), args.name)
    a = r["summary"]["all"]
    print(f"Merged {len(args.results)} files: Hit@10 {_f(a['hit_at_k'])}, Recall@10 {_f(a['recall_at_k'])}, "
          f"failed {a['failed']}. See {Path(args.out) / 'summary.md'}")
    return 0


def cmd_validate(args) -> int:
    qs = load_questions(args.questions)
    counts: dict[tuple[str, str], int] = {}
    for q in qs.questions:
        counts[(q.repo, q.type)] = counts.get((q.repo, q.type), 0) + 1
    print(f"{args.questions}: {len(qs.questions)} questions, valid")
    for (repo, t), n in sorted(counts.items()):
        commit = qs.repos[repo].commit or "no commit given"
        print(f"  {repo} ({commit}): {t} x {n}")
    return 0


def cmd_terms(args) -> int:
    from .adapters.ripgrep import extract_terms
    terms = extract_terms(args.query)
    if not terms:
        print("no search terms")
        return 1
    for t in terms:
        kind = "code, case-sensitive, whole word" if t.code else "prose, case-insensitive, substring"
        print(f"  -e '{t.regex}'   ({kind}; from {t.text!r})")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vetaal-eval", description="Score code search tools on a question set.")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run one tool over the questions and write results")
    r.add_argument("--questions", required=True, help="question file (.toml or .json)")
    r.add_argument("--tools", help="tool config file (.toml); omit to use the built-in ripgrep baseline")
    r.add_argument("--tool", help="tool name from the config file")
    r.add_argument("--repo", action="append", metavar="NAME=PATH", help="checkout path for a repo (repeatable)")
    r.add_argument("--out", help="output folder (default results/<tool>)")
    r.add_argument("--k", type=int, default=10, help="cut-off for Recall@K and MRR (default 10)")
    r.add_argument("--repeat", type=int, default=1, help="measured calls per question, for latency")
    r.add_argument("--warmup", type=int, default=0, help="unmeasured calls per question before measuring")
    r.add_argument("--types", help="comma-separated subset of symbol,keyword,conceptual")
    r.add_argument("--allow-commit-mismatch", action="store_true")
    r.add_argument("--quiet", action="store_true")
    r.add_argument("--no-doc-extension", action="store_true",
        help="score against the accepted ranges as written, without extending them over attached docs and attributes")
    r.add_argument("--only-repo", action="append", metavar="NAME",
                   help="score only the questions for this repo (repeatable)")
    r.set_defaults(func=cmd_run)

    m = sub.add_parser("merge", help="combine results.json files (e.g. one per repo) and recompute the summary")
    m.add_argument("results", nargs="+")
    m.add_argument("--out", required=True)
    m.add_argument("--name", help="tool name for the merged result")
    m.set_defaults(func=cmd_merge)

    v = sub.add_parser("validate", help="check a question file")
    v.add_argument("questions")
    v.set_defaults(func=cmd_validate)

    t = sub.add_parser("terms", help="show the ripgrep patterns the baseline builds from a question")
    t.add_argument("query")
    t.set_defaults(func=cmd_terms)

    args = p.parse_args(argv)
    if getattr(args, "k", 1) < 1 or getattr(args, "repeat", 1) < 1 or getattr(args, "warmup", 0) < 0:
        p.error("--k and --repeat must be at least 1, --warmup at least 0")
    try:
        return args.func(args)
    except QuestionFileError as e:
        print(f"question file error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
