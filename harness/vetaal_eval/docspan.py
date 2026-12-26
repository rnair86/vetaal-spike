"""Extend accepted line ranges upward over directly attached docs and attributes.

the owner, 2026-12-26: "extend each accepted range upward to include attached docs and
attributes", so a chunk that starts at the doc comment is not marked wrong
(tokio's spawn_blocking has 7 lines of code under 137 lines of docs).

Working upward from the line above start_line, a line is attached when it is
  - an outer doc comment (`///` or `//!`), or
  - an attribute line starting `#[` or `#![`, or the last line of a multi-line attribute
    whose `#[` line is found above it with balanced brackets, or
  - the last line of a `/** ... */` or `/*! ... */` block, which takes the whole block.
The scan stops at the first line that is none of these: a blank line, a plain `//`
comment, code. The end line never changes.

the owner, 2026-12-26 (Job 5): extend TypeScript ranges over attached `/** */` comments and
decorators, and Python ranges over decorators, for every tool. So for .ts/.tsx/.mts/.cts a
line is attached when it is a decorator (`@name...`, or the last line of a multi-line
decorator whose `@` line is found above it with balanced brackets) or the last line of a
`/** ... */` block; for .py/.pyi only decorators count. Other files keep their range.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .questions import Question

MAX_ATTR_LINES = 40


def _balanced_attr_start(lines: list[str], last: int) -> int | None:
    """Index of the `#[` line that opens a multi-line attribute ending at `last`."""
    for top in range(last - 1, max(-1, last - MAX_ATTR_LINES), -1):
        if lines[top].lstrip().startswith(("#[", "#![")):
            depth = 0
            for ch in "\n".join(lines[top:last + 1]):
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
            return top if depth == 0 else None
    return None


def _block_doc_start(lines: list[str], last: int) -> int | None:
    for top in range(last, -1, -1):
        s = lines[top].lstrip()
        if s.startswith(("/**", "/*!")):
            return top
        if top != last and "*/" in s:
            return None
    return None


def attached_start(lines: list[str], start_line: int) -> int:
    """1-based first line of the docs/attributes attached above `start_line`."""
    top = start_line - 1          # 0-based index of the definition's first line
    i = top - 1
    while i >= 0:
        s = lines[i].strip()
        if s.startswith(("///", "//!", "#[", "#![")):
            top = i
            i -= 1
            continue
        if s.endswith("]"):
            j = _balanced_attr_start(lines, i)
            if j is not None:
                top, i = j, j - 1
                continue
        if s.endswith("*/"):
            j = _block_doc_start(lines, i)
            if j is not None:
                top, i = j, j - 1
                continue
        break
    return top + 1


TS_EXT = (".ts", ".tsx", ".mts", ".cts")
PY_EXT = (".py", ".pyi")


def _balanced_decorator_start(lines: list[str], last: int) -> int | None:
    """Index of the `@` line that opens a multi-line decorator ending at `last`."""
    for top in range(last - 1, max(-1, last - MAX_ATTR_LINES), -1):
        if lines[top].lstrip().startswith("@"):
            # Brackets must stay open on every line before `last` and close on `last`.
            depth = 0
            for k in range(top, last + 1):
                for ch in lines[k]:
                    if ch in "([{":
                        depth += 1
                    elif ch in ")]}":
                        depth -= 1
                if (k < last and depth <= 0) or (k == last and depth != 0):
                    return None
            return top
    return None


def attached_start_lang(lines: list[str], start_line: int, path: str) -> int:
    """attached_start for Rust; the decorator / JSDoc rule for TypeScript and Python."""
    if path.endswith(".rs"):
        return attached_start(lines, start_line)
    ts = path.endswith(TS_EXT)
    if not ts and not path.endswith(PY_EXT):
        return start_line
    top = start_line - 1
    i = top - 1
    while i >= 0:
        s = lines[i].strip()
        if s.startswith("@"):
            top = i
            i -= 1
            continue
        if s.endswith((")", "]", "}")) and s and not s.startswith(("//", "#")):
            j = _balanced_decorator_start(lines, i)
            if j is not None:
                top, i = j, j - 1
                continue
        if ts and s.endswith("*/"):
            j = _block_doc_start(lines, i)
            if j is not None and lines[j].lstrip().startswith("/**"):
                top, i = j, j - 1
                continue
        break
    return top + 1


def extend_questions(questions: list[Question], repo_paths: dict[str, str]) -> tuple[list[Question], list[dict]]:
    """Return questions with extended ranges, and a log of every change."""
    cache: dict[str, list[str]] = {}
    log: list[dict] = []
    out: list[Question] = []
    for q in questions:
        new_exp = []
        for e in q.expected:
            if e.lines is None or not e.path.endswith((".rs",) + TS_EXT + PY_EXT):
                new_exp.append(e)
                continue
            fp = Path(repo_paths[q.repo]) / e.path
            key = str(fp)
            if key not in cache:
                try:
                    cache[key] = fp.read_text(encoding="utf-8", errors="replace").split("\n")
                except OSError:
                    cache[key] = []
            lines = cache[key]
            if not lines:
                new_exp.append(e)
                continue
            start = attached_start_lang(lines, e.lines[0], e.path)
            if start != e.lines[0]:
                log.append({"question_id": q.id, "path": e.path, "symbol": e.symbol,
                            "lines": list(e.lines), "extended_lines": [start, e.lines[1]]})
            new_exp.append(replace(e, lines=(start, e.lines[1])))
        out.append(replace(q, expected=tuple(new_exp)))
    return out, log
