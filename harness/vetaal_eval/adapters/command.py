"""Runs any command-line search tool once per question and reads its stdout.

Config keys: command (argv list with templates), cwd, env, timeout_s, and [result]
(see base.parse_hits). Tokens are counted on the whole of stdout.
"""

from __future__ import annotations

import os
import subprocess

from .base import Adapter, AdapterError, Context, SearchResponse, embedded_error, fill_template, parse_hits


class CommandAdapter(Adapter):
    name = "command"

    def __init__(self, config: dict):
        super().__init__(config)
        if "command" not in config:
            raise AdapterError("command adapter needs 'command'")
        self.mapping = config.get("result", {"format": "json", "items": "hits"})

    def describe(self) -> dict:
        return {"adapter": self.name, "command": self.config["command"], "result": self.mapping}

    def search(self, ctx: Context) -> SearchResponse:
        argv = [str(a) for a in fill_template(list(self.config["command"]), ctx)]
        env = dict(os.environ)
        env.update(fill_template(dict(self.config.get("env", {})), ctx))
        cwd = fill_template(self.config.get("cwd"), ctx) if self.config.get("cwd") else None
        timeout = float(self.config.get("timeout_s", 120))
        try:
            proc = subprocess.run(argv, capture_output=True, cwd=cwd, env=env, timeout=timeout)
        except subprocess.TimeoutExpired:
            return SearchResponse([], "", error=f"timed out after {timeout} s")
        except OSError as e:
            return SearchResponse([], "", error=f"could not run {argv[0]!r}: {e}")
        out = proc.stdout.decode("utf-8", errors="replace")
        if proc.returncode != 0:
            return SearchResponse([], out, error=f"exit {proc.returncode}: "
                                                 f"{proc.stderr.decode(errors='replace')[:300]}")
        err = embedded_error(out, None, self.mapping)
        if err:
            return SearchResponse([], out, error=err)
        try:
            hits = parse_hits(out, None, self.mapping, ctx.repo_path)
        except AdapterError as e:
            return SearchResponse([], out, error=str(e))
        return SearchResponse(hits, out)
