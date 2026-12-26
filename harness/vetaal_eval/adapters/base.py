"""Adapter interface and the shared pieces: argument templates and result parsing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..questions import Question, normalize_path
from ..scoring import Hit


class AdapterError(RuntimeError):
    pass


@dataclass
class SearchResponse:
    hits: list[Hit]
    returned_text: str                  # everything the tool returned; tokens are counted on this
    error: str | None = None
    extras: dict = field(default_factory=dict)


@dataclass
class Context:
    """What an adapter needs to answer one question."""
    question: Question
    repo_name: str
    repo_path: str
    k: int


class Adapter:
    name = "base"

    def __init__(self, config: dict):
        self.config = config

    def describe(self) -> dict:
        """Version and settings, recorded in results.json."""
        return {"adapter": self.name}

    def search(self, ctx: Context) -> SearchResponse:
        raise NotImplementedError

    def close(self) -> None:
        pass


# ---------------------------------------------------------------- templates

def fill_template(value, ctx: Context):
    """Replace {query} {repo} {repo_path} {k} {id} {type} in strings, recursively.

    A string that is exactly "{k}" becomes the integer k, so it can be passed as a
    JSON number to tools that expect one.
    """
    if isinstance(value, str):
        if value == "{k}":
            return ctx.k
        subs = {"query": ctx.question.query, "repo": ctx.repo_name, "repo_path": ctx.repo_path,
                "k": str(ctx.k), "id": ctx.question.id, "type": ctx.question.type}
        return re.sub(r"\{(query|repo|repo_path|k|id|type)\}", lambda m: subs[m.group(1)], value)
    if isinstance(value, list):
        return [fill_template(v, ctx) for v in value]
    if isinstance(value, dict):
        return {k: fill_template(v, ctx) for k, v in value.items()}
    return value


# ---------------------------------------------------------------- result parsing

def _dig(obj, dotted: str):
    if not dotted:
        return obj
    for part in dotted.split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit():
            obj = obj[int(part)] if int(part) < len(obj) else None
        else:
            return None
    return obj


def _as_int(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def relativize(path: str, repo_path: str) -> str:
    p = normalize_path(str(path))
    if p.startswith("file://"):
        p = p[len("file://"):]
    root = normalize_path(str(Path(repo_path).resolve())).rstrip("/") + "/"
    raw_root = normalize_path(repo_path).rstrip("/") + "/"
    for r in (root, raw_root):
        if p.startswith(r):
            return p[len(r):]
    return p


def embedded_error(text: str, structured, mapping: dict) -> str | None:
    """An error reported inside a successful response, per the [result] mapping.

    error_regex      the returned text matches this regex (searched, not anchored);
    error_field      a dot path into the JSON result; with error_ok_values (a list), any
                     other value is an error; without it, any non-empty value is an error.
    Such a response is recorded as a failed question, not as an empty result.
    """
    rx = mapping.get("error_regex")
    if rx and re.search(rx, text or ""):
        return f"error inside a successful response: {(text or '')[:300]}"
    field_path = mapping.get("error_field")
    if field_path:
        data = structured
        if data is None:
            try:
                data = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                data = None
        value = _dig(data, field_path) if isinstance(data, (dict, list)) else None
        ok = mapping.get("error_ok_values")
        if value is not None and ((ok is not None and value not in ok) or (ok is None and value)):
            return f"error inside a successful response: {field_path} = {str(value)[:300]}"
    return None


def parse_hits(text: str, structured, mapping: dict, repo_path: str) -> list[Hit]:
    """Turn a tool's output into ranked hits, using the [result] mapping from the tool config.

    format = "json":  parse `structured` if given, else the text as JSON; `items` is a dot
                      path to the result list; the other keys name each item's fields.
    format = "regex": one hit per line matching `pattern`, which may use the named groups
                      path, line, start_line, end_line, symbol. Consecutive lines with the
                      same path and no symbol merge into one hit, like grep output per
                      file, unless merge = false.
    """
    fmt = mapping.get("format", "json")
    if fmt == "json":
        data = structured
        if data is None:
            try:
                data = json.loads(text)
            except json.JSONDecodeError as e:
                raise AdapterError(f"result is not JSON: {e}") from e
        items = _dig(data, mapping.get("items", ""))
        if not isinstance(items, list):
            raise AdapterError(f"result has no list at {mapping.get('items', '')!r}")
        hits = []
        for it in items:
            if isinstance(it, str):
                hits.append(Hit(path=relativize(it, repo_path)))
                continue
            if not isinstance(it, dict):
                continue
            path = _dig(it, mapping.get("path", "path"))
            if not path:
                continue
            start = _as_int(_dig(it, mapping.get("start_line", "start_line")))
            end = _as_int(_dig(it, mapping.get("end_line", "end_line")))
            symbol = _dig(it, mapping.get("symbol", "symbol"))
            body = _dig(it, mapping.get("text", "text"))
            hits.append(Hit(path=relativize(path, repo_path), start_line=start, end_line=end,
                            symbol=symbol if isinstance(symbol, str) else None,
                            text=body if isinstance(body, str) else ""))
        return hits
    if fmt == "regex":
        pat = re.compile(mapping["pattern"])
        hits: list[Hit] = []
        for line in text.splitlines():
            m = pat.search(line)
            if not m:
                continue
            g = m.groupdict()
            path = relativize(g["path"], repo_path)
            start = _as_int(g.get("start_line") or g.get("line"))
            end = _as_int(g.get("end_line")) if g.get("end_line") else start
            symbol = g.get("symbol")
            if (mapping.get("merge", True) and hits and not symbol and hits[-1].path == path
                    and hits[-1].symbol is None):
                prev = hits[-1]
                prev.lines = prev.lines + ((start,) if start else ())
                prev.text += "\n" + line
                continue
            if symbol or g.get("end_line"):
                hits.append(Hit(path=path, start_line=start, end_line=end, symbol=symbol or None, text=line))
            else:
                hits.append(Hit(path=path, lines=(start,) if start else (), text=line))
        return hits
    raise AdapterError(f"unknown result format {fmt!r}")
