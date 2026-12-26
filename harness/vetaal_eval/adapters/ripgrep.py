r"""ripgrep baseline: turns a question into patterns, runs rg once, ranks results.

Three modes (config `mode`; README.md, "ripgrep baseline", has the full rules):
  windows  (default, the main baseline) each match plus 20 lines either side
           (`context`), overlapping windows in one file merged into one result.
  lines    each matching line is its own result.
  grouped  the original baseline, kept as a diagnostic: one result per file with
           up to `max_lines_per_file` matching lines.

How a question becomes patterns:
  * Symbol questions (type "symbol", in windows and lines modes): search for the
    definition of the last part of the first backticked name, with
    `\b(fn|struct|enum|trait|union|type|const|static|mod|class|def|func|interface)\s+NAME\b`
    or `macro_rules!\s*NAME\b`. If nothing matches, fall back to the keyword rule.
  * Everything else (and grouped mode): code terms and prose terms as below.
     1. Code terms. Text inside backticks is split on anything that is not a letter, digit
        or underscore. Words outside backticks that look like identifiers (contain "_" or a
        lower-to-upper case change) are code terms too. Matched case-sensitively as whole
        words. Parts shorter than 2 characters are dropped.
     2. Prose terms. Every other word of 3+ letters that is not a stop word is lowercased,
        lightly stemmed (drop a trailing "ing", "ed", "es" or "s" while 4+ characters
        remain) and matched case-insensitively anywhere in a word.
     3. All terms go to one rg call, with rg's default file filtering and --no-config.

Ranking (fixed; never looks at expected answers):
  * Definitions: files containing more of the name's other code terms first (for
    `Type::method`, files that mention `Type`), then paths with no test/tests/benches/
    examples/fixtures segment, then path, then line.
  * lines mode: (distinct code terms on the line, distinct terms on the line, distinct
    terms in the file) descending, then path, then line.
  * windows mode: (distinct code terms in the window, distinct terms in the window,
    matches in the window) descending, then path, then start line.
  * grouped mode: (distinct code terms, distinct terms, total matches) per file
    descending, then path.
The top `max_results` (default 10; grouped: `max_files`, default 10) are returned, as text
that is token-counted: windows as a `path:start-end` header and numbered lines, lines and
grouped results as `path:line:text`. Lines are cut at 300 characters.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from ..scoring import Hit
from .base import Adapter, AdapterError, Context, SearchResponse, relativize

STOP_WORDS = frozenset("""
a about above after again all also am an and any are as at be because been before being
below between both but by can could did do does doing done down during each every few for
from further get gets got had has have having he her here hers how i if in into is it its
itself just me more most my no nor not now of off on once only or other our out over own
same she should so some such than that the their them then there these they this those
through to too under until up us very was we were what when where which while who whom why
will with would you your yours rather without within instead whether
defined define defines definition implemented implement implements implementation located
code file files function functions method methods find show happen happens handled handle
handles does make makes made use used uses using way work works thing things part
""".split())

MAX_COLUMNS = 300
DEF_KEYWORDS = "fn|struct|enum|trait|union|type|const|static|mod|class|def|func|interface"
TEST_SEGMENTS = frozenset({"test", "tests", "benches", "examples", "fixtures"})
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class Term:
    text: str          # what the user sees
    regex: str         # the rg / Python regex
    code: bool         # True: from a backtick span or an identifier-looking word


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _looks_like_identifier(word: str) -> bool:
    return "_" in word.strip("_") or re.search(r"[a-z][A-Z]", word) is not None


def extract_terms(query: str) -> list[Term]:
    terms: list[Term] = []
    seen: set[str] = set()

    def add(t: Term) -> None:
        if t.regex not in seen:
            seen.add(t.regex)
            terms.append(t)

    spans = re.findall(r"`([^`]+)`", query)
    for span in spans:
        for part in _IDENT.findall(span):
            if len(part) >= 2:
                add(Term(part, r"\b" + re.escape(part) + r"\b", True))
    rest = re.sub(r"`[^`]*`", " ", query)
    for word in _IDENT.findall(rest):
        if _looks_like_identifier(word) and len(word) >= 2:
            add(Term(word, r"\b" + re.escape(word) + r"\b", True))
            continue
        low = word.lower()
        if len(low) < 3 or low in STOP_WORDS or not low.isalpha():
            continue
        stem = _stem(low)
        add(Term(stem, "(?i:" + re.escape(stem) + ")", False))
    return terms


@dataclass
class _FileMatches:
    path: str
    terms: set[str] = field(default_factory=set)
    code_terms: set[str] = field(default_factory=set)
    matches: int = 0
    lines: list[tuple[int, str]] = field(default_factory=list)


def definition_term(query: str) -> str | None:
    """Last identifier of the first backticked span, e.g. `Searcher::search_path` -> search_path."""
    spans = re.findall(r"`([^`]+)`", query)
    for span in spans:
        parts = [p for p in _IDENT.findall(span) if len(p) >= 2]
        if parts:
            return parts[-1]
    return None


def _is_test_path(path: str) -> bool:
    return any(seg in TEST_SEGMENTS for seg in path.split("/")[:-1])


def _cut(text: str) -> str:
    text = text.rstrip("\r\n")
    return text[:MAX_COLUMNS] + " [...]" if len(text) > MAX_COLUMNS else text


@dataclass
class _Line:
    path: str
    line: int
    text: str
    terms: set[str] = field(default_factory=set)
    code_terms: set[str] = field(default_factory=set)
    matches: int = 0


class RipgrepAdapter(Adapter):
    name = "ripgrep"

    def __init__(self, config: dict):
        super().__init__(config)
        self.rg = config.get("binary") or shutil.which("rg")
        if not self.rg:
            raise AdapterError("ripgrep (rg) is not on PATH")
        self.mode = config.get("mode", "windows")
        if self.mode not in ("windows", "lines", "grouped"):
            raise AdapterError("ripgrep mode must be windows, lines or grouped")
        self.context = int(config.get("context", 20))
        self.max_results = int(config.get("max_results", 10))
        self.max_files = int(config.get("max_files", 10))
        self.max_lines = int(config.get("max_lines_per_file", 20))
        self.timeout = float(config.get("timeout_s", 60))
        self.extra_args = list(config.get("extra_args", []))
        out = subprocess.run([self.rg, "--version"], capture_output=True, text=True)
        self.version = out.stdout.splitlines()[0] if out.stdout else "unknown"

    def describe(self) -> dict:
        d = {"adapter": self.name, "version": self.version, "mode": self.mode,
             "extra_args": self.extra_args}
        if self.mode == "grouped":
            d.update(max_files=self.max_files, max_lines_per_file=self.max_lines,
                     ranking="distinct code terms, distinct terms, total matches, path")
        else:
            d.update(max_results=self.max_results, symbol_questions="definition search on the last name part")
            if self.mode == "windows":
                d["context_lines"] = self.context
        return d

    # ------------------------------------------------------------------ rg
    def _run_rg(self, patterns: list[str], ctx: Context) -> tuple[list[dict] | None, str | None]:
        cmd = [self.rg, "--no-config", "--json", *self.extra_args]
        for pat in patterns:
            cmd += ["-e", pat]
        cmd += ["--", ctx.repo_path]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            return None, f"rg timed out after {self.timeout} s"
        if proc.returncode not in (0, 1):  # 1 = no matches
            return None, f"rg exit {proc.returncode}: {proc.stderr.decode(errors='replace')[:500]}"
        events = []
        for raw in proc.stdout.splitlines():
            ev = json.loads(raw)
            if ev.get("type") == "match":
                events.append(ev["data"])
        return events, None

    def _lines(self, events: list[dict], ctx: Context, compiled) -> list[_Line]:
        out = []
        for d in events:
            path_raw = d["path"].get("text") or d["path"].get("bytes", "")
            ln = _Line(relativize(path_raw, ctx.repo_path), d.get("line_number") or 0,
                       _cut(d["lines"].get("text") or ""))
            for sm in d.get("submatches", []):
                txt = sm["match"].get("text") or ""
                ln.matches += 1
                for t, rx in compiled:
                    if rx.search(txt):
                        ln.terms.add(t.regex)
                        if t.code:
                            ln.code_terms.add(t.regex)
            out.append(ln)
        return out

    def _read(self, ctx: Context, rel: str, cache: dict) -> list[str]:
        if rel not in cache:
            try:
                with open(f"{ctx.repo_path}/{rel}", encoding="utf-8", errors="replace") as f:
                    cache[rel] = f.read().split("\n")
            except OSError:
                cache[rel] = []
        return cache[rel]

    # ------------------------------------------------------------------ search
    def search(self, ctx: Context) -> SearchResponse:
        if self.mode == "grouped":
            return self._search_grouped(ctx)
        extras: dict = {"mode": self.mode}
        lines: list[_Line] | None = None
        if ctx.question.type == "symbol":
            name = definition_term(ctx.question.query)
            if name:
                pats = [rf"\b({DEF_KEYWORDS})\s+{re.escape(name)}\b", rf"macro_rules!\s*{re.escape(name)}\b"]
                events, err = self._run_rg(pats, ctx)
                if err:
                    return SearchResponse([], "", error=err)
                extras["definition_name"] = name
                if events:
                    lines = self._rank_definitions(self._lines(events, ctx, []), ctx)
                    extras["strategy"] = "definition"
        if lines is None:
            terms = extract_terms(ctx.question.query)
            if not terms:
                return SearchResponse([], "", error="no search terms in the question")
            compiled = [(t, re.compile(t.regex)) for t in terms]
            events, err = self._run_rg([t.regex for t in terms], ctx)
            if err:
                return SearchResponse([], "", error=err)
            extras["strategy"] = "keywords" if ctx.question.type != "symbol" else "keywords (no definition found)"
            extras["terms"] = [{"text": t.text, "regex": t.regex, "code": t.code} for t in terms]
            lines = self._lines(events, ctx, compiled)
            if self.mode == "lines":
                file_terms: dict[str, set] = {}
                for ln in lines:
                    file_terms.setdefault(ln.path, set()).update(ln.terms)
                lines.sort(key=lambda l: (-len(l.code_terms), -len(l.terms), -len(file_terms[l.path]),
                                          l.path, l.line))
            ranked_for_windows = lines
        else:
            ranked_for_windows = lines
        extras["matching_lines"] = len(lines)
        extras["full_output"] = "\n".join(f"{l.path}:{l.line}:{l.text}" for l in lines)
        if self.mode == "lines":
            top = lines[: self.max_results]
            hits = [Hit(path=l.path, start_line=l.line, end_line=l.line, text=l.text) for l in top]
            text = "\n".join(f"{l.path}:{l.line}:{l.text}" for l in top)
            return SearchResponse(hits, text, extras=extras)
        return self._windows(ranked_for_windows, ctx, extras, definitions=extras.get("strategy") == "definition")

    def _rank_definitions(self, lines: list[_Line], ctx: Context) -> list[_Line]:
        others = [p for p in _IDENT.findall(" ".join(re.findall(r"`([^`]+)`", ctx.question.query)))
                  if len(p) >= 2][:-1]
        cache: dict = {}
        score: dict[str, int] = {}
        for ln in lines:
            if ln.path not in score:
                body = "\n".join(self._read(ctx, ln.path, cache))
                score[ln.path] = sum(1 for o in others if re.search(rf"\b{re.escape(o)}\b", body))
        return sorted(lines, key=lambda l: (-score[l.path], _is_test_path(l.path), l.path, l.line))

    def _windows(self, lines: list[_Line], ctx: Context, extras: dict, definitions: bool) -> SearchResponse:
        cache: dict = {}
        by_file: dict[str, list[_Line]] = {}
        for ln in lines:
            by_file.setdefault(ln.path, []).append(ln)
        windows = []   # (rank key, path, start, end)
        for path, ls in by_file.items():
            n = len(self._read(ctx, path, cache)) or max(l.line for l in ls)
            ls = sorted(ls, key=lambda l: l.line)
            cur = None
            for ln in ls:
                a, b = max(1, ln.line - self.context), min(n, ln.line + self.context)
                if cur and a <= cur["end"]:
                    cur["end"] = max(cur["end"], b)
                    cur["lines"].append(ln)
                else:
                    cur = {"path": path, "start": a, "end": b, "lines": [ln]}
                    windows.append(cur)
        for w in windows:
            ls = w["lines"]
            if definitions:
                first = min(lines.index(l) for l in ls)
                w["key"] = (first,)
            else:
                code = set().union(*(l.code_terms for l in ls))
                terms = set().union(*(l.terms for l in ls))
                w["key"] = (-len(code), -len(terms), -sum(l.matches for l in ls), w["path"], w["start"])
        windows.sort(key=lambda w: w["key"])
        top = windows[: self.max_results]
        hits, blocks = [], []
        for w in top:
            src = self._read(ctx, w["path"], cache)
            body = [f"{i}: {_cut(src[i - 1]) if i - 1 < len(src) else ''}" for i in range(w["start"], w["end"] + 1)]
            block = f"{w['path']}:{w['start']}-{w['end']}\n" + "\n".join(body)
            blocks.append(block)
            hits.append(Hit(path=w["path"], start_line=w["start"], end_line=w["end"], text=block))
        extras["windows_total"] = len(windows)
        return SearchResponse(hits, "\n\n".join(blocks), extras=extras)

    def _search_grouped(self, ctx: Context) -> SearchResponse:
        terms = extract_terms(ctx.question.query)
        if not terms:
            return SearchResponse([], "", error="no search terms in the question")
        compiled = [(t, re.compile(t.regex)) for t in terms]
        events, err = self._run_rg([t.regex for t in terms], ctx)
        if err:
            return SearchResponse([], "", error=err)
        files: dict[str, _FileMatches] = {}
        full_lines: list[str] = []
        for ln in self._lines(events, ctx, compiled):
            fm = files.setdefault(ln.path, _FileMatches(ln.path))
            fm.lines.append((ln.line, ln.text))
            full_lines.append(f"{ln.path}:{ln.line}:{ln.text}")
            fm.matches += ln.matches
            fm.terms |= ln.terms
            fm.code_terms |= ln.code_terms
        ranked = sorted(files.values(),
                        key=lambda f: (-len(f.code_terms), -len(f.terms), -f.matches, f.path))
        top = ranked[: self.max_files] if self.max_files > 0 else ranked
        hits: list[Hit] = []
        out_lines: list[str] = []
        for f in top:
            shown = f.lines if self.max_lines <= 0 else f.lines[: self.max_lines]
            block = [f"{f.path}:{n}:{txt}" for n, txt in shown]
            out_lines.extend(block)
            hits.append(Hit(path=f.path, lines=tuple(n for n, _ in shown), text="\n".join(block)))
        return SearchResponse(hits, "\n".join(out_lines), extras={
            "mode": "grouped",
            "terms": [{"text": t.text, "regex": t.regex, "code": t.code} for t in terms],
            "files_matched": len(files),
            "total_matches": sum(f.matches for f in files.values()),
            "full_output": "\n".join(full_lines),
        })
