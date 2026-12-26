"""Question files (TOML or JSON). The format is documented in README.md."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

QUESTION_TYPES = ("symbol", "keyword", "conceptual")


class QuestionFileError(ValueError):
    pass


@dataclass(frozen=True)
class Expected:
    path: str                                # repo-relative, forward slashes
    symbol: str | None = None                # e.g. "Searcher::search_path"
    lines: tuple[int, int] | None = None     # inclusive line range of that symbol


@dataclass(frozen=True)
class Question:
    id: str
    type: str
    repo: str
    query: str
    expected: tuple[Expected, ...]
    match: str = "all"                       # "all": recall counts each item; "any": one is enough
    notes: str = ""


@dataclass
class Repo:
    name: str
    commit: str | None = None
    path: str | None = None


@dataclass
class QuestionSet:
    repos: dict[str, Repo]
    questions: list[Question]
    source: str = ""
    version: int = 1
    meta: dict = field(default_factory=dict)


def normalize_path(p: str) -> str:
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _err(where: str, msg: str) -> QuestionFileError:
    return QuestionFileError(f"{where}: {msg}")


def _parse_expected(raw, where: str) -> Expected:
    if isinstance(raw, str):
        raw = {"path": raw}
    if not isinstance(raw, dict):
        raise _err(where, "each expected item must be a table/object or a path string")
    unknown = set(raw) - {"path", "symbol", "lines", "start_line", "end_line"}
    if unknown:
        raise _err(where, f"unknown keys {sorted(unknown)}")
    if "start_line" in raw or "end_line" in raw:  # Job 1 spelling of `lines`
        if "lines" in raw:
            raise _err(where, "give either 'lines' or 'start_line'/'end_line', not both")
        if "start_line" not in raw or "end_line" not in raw:
            raise _err(where, "'start_line' and 'end_line' go together")
        raw = dict(raw, lines=[raw["start_line"], raw["end_line"]])
    path = raw.get("path")
    if not isinstance(path, str) or not path.strip():
        raise _err(where, "'path' is required")
    path = normalize_path(path.strip())
    if path.startswith("/") or (len(path) > 1 and path[1] == ":") or ".." in path.split("/"):
        raise _err(where, f"'path' must be relative to the repo root: {path!r}")
    symbol = raw.get("symbol")
    if symbol is not None and (not isinstance(symbol, str) or not symbol.strip()):
        raise _err(where, "'symbol' must be a non-empty string")
    lines = raw.get("lines")
    if lines is not None:
        if (not isinstance(lines, list) or len(lines) != 2
                or not all(isinstance(x, int) and not isinstance(x, bool) for x in lines)
                or lines[0] < 1 or lines[0] > lines[1]):
            raise _err(where, "'lines' must be [start, end] with 1 <= start <= end")
        lines = (lines[0], lines[1])
    return Expected(path=path, symbol=symbol.strip() if symbol else None, lines=lines)


def parse_question_set(data: dict, source: str = "") -> QuestionSet:
    if not isinstance(data, dict):
        raise _err(source, "top level must be a table/object")
    version = data.get("version", 1)
    if version != 1:
        raise _err(source, f"unsupported version {version!r} (expected 1)")

    repos: dict[str, Repo] = {}
    for name, raw in (data.get("repos") or {}).items():
        if not isinstance(raw, dict):
            raise _err(f"repos.{name}", "must be a table/object")
        unknown = set(raw) - {"commit", "path", "url"}
        if unknown:
            raise _err(f"repos.{name}", f"unknown keys {sorted(unknown)}")
        repos[name] = Repo(name=name, commit=raw.get("commit") or None, path=raw.get("path") or None)

    default_match = data.get("match", "all")
    if default_match not in ("all", "any"):
        raise _err(source, "top-level 'match' must be 'all' or 'any'")

    raw_qs = data.get("questions")
    if not isinstance(raw_qs, list) or not raw_qs:
        raise _err(source, "'questions' must be a non-empty list")

    seen: set[str] = set()
    questions: list[Question] = []
    for i, rq in enumerate(raw_qs):
        where = f"questions[{i}]"
        if not isinstance(rq, dict):
            raise _err(where, "must be a table/object")
        unknown = set(rq) - {"id", "type", "repo", "query", "question", "expected", "match", "notes", "note"}
        if unknown:
            raise _err(where, f"unknown keys {sorted(unknown)}")
        qid = rq.get("id")
        if not isinstance(qid, str) or not qid.strip():
            raise _err(where, "'id' is required")
        where = f"question {qid!r}"
        if qid in seen:
            raise _err(where, "duplicate id")
        seen.add(qid)
        qtype = rq.get("type")
        if qtype not in QUESTION_TYPES:
            raise _err(where, f"'type' must be one of {QUESTION_TYPES}, got {qtype!r}")
        repo = rq.get("repo")
        if not isinstance(repo, str) or not repo:
            raise _err(where, "'repo' is required")
        if repo not in repos:
            repos[repo] = Repo(name=repo)  # path can come from the command line
        if "query" in rq and "question" in rq:
            raise _err(where, "give either 'query' or 'question', not both")
        query = rq.get("query", rq.get("question"))  # Job 1 writes `question`
        if not isinstance(query, str) or not query.strip():
            raise _err(where, "'query' (or 'question') is required")
        match = rq.get("match", default_match)
        if match not in ("all", "any"):
            raise _err(where, "'match' must be 'all' or 'any'")
        raw_exp = rq.get("expected")
        if not isinstance(raw_exp, list) or not raw_exp:
            raise _err(where, "'expected' must be a non-empty list")
        expected = tuple(_parse_expected(e, f"{where} expected[{j}]") for j, e in enumerate(raw_exp))
        questions.append(Question(id=qid, type=qtype, repo=repo, query=query.strip(),
                                  expected=expected, match=match, notes=rq.get("notes", rq.get("note", "")) or ""))
    meta = {k: v for k, v in data.items() if k not in ("version", "repos", "questions", "match")}
    return QuestionSet(repos=repos, questions=questions, source=source, version=version, meta=meta)


def load_questions(path: str | Path) -> QuestionSet:
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix.lower() == ".toml":
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except tomllib.TOMLDecodeError as e:
            raise QuestionFileError(f"{path}: {e}") from e
    elif path.suffix.lower() == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise QuestionFileError(f"{path}: {e}") from e
    else:
        raise QuestionFileError(f"{path}: use a .toml or .json file")
    return parse_question_set(data, source=str(path))
