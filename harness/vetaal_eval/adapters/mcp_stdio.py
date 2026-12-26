"""Runs an MCP server over stdio (newline-delimited JSON-RPC 2.0) and calls one tool.

One server process is started per repo and reused for every question on that repo.
Latency is measured per tools/call, from writing the request to reading the response;
server start-up and `initialize` time are recorded separately in extras.

Server-to-client requests are answered: `roots/list` with the repo being searched,
`ping` with an empty result, anything else with JSON-RPC error -32601. Notifications
from the server (logging, progress) are ignored. The server's stderr goes to a log file.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from .base import embedded_error, Adapter, AdapterError, Context, SearchResponse, fill_template, parse_hits

PROTOCOL_VERSION = "2025-06-18"


class McpSession:
    def __init__(self, argv: list[str], cwd: str | None, env: dict | None, log_path: Path,
                 roots: list[dict], startup_timeout: float):
        self.roots = roots
        self.log = open(log_path, "ab")
        full_env = dict(os.environ)
        if env:
            full_env.update(env)
        t0 = time.perf_counter()
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=self.log, cwd=cwd, env=full_env)
        except OSError as e:
            self.log.close()
            raise AdapterError(f"could not start MCP server {argv!r}: {e}") from e
        self._q: queue.Queue = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._next_id = 1
        init = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"roots": {"listChanged": False}},
            "clientInfo": {"name": "vetaal-eval", "version": "0.1.0"},
        }, timeout=startup_timeout)
        self.server_info = init.get("serverInfo", {})
        self.protocol_version = init.get("protocolVersion")
        self.notify("notifications/initialized", {})
        self.startup_ms = (time.perf_counter() - t0) * 1000

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            raw = raw.strip()
            if not raw:
                continue
            try:
                self._q.put(json.loads(raw))
            except json.JSONDecodeError:
                self._q.put({"_bad_line": raw[:500].decode(errors="replace")})
        self._q.put(None)  # EOF

    def _send(self, msg: dict) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise AdapterError(f"MCP server closed its input: {e}") from e

    def notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _answer_server_request(self, msg: dict) -> None:
        method = msg.get("method")
        if method == "roots/list":
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {"roots": self.roots}})
        elif method == "ping":
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
        else:
            self._send({"jsonrpc": "2.0", "id": msg["id"],
                        "error": {"code": -32601, "message": f"client does not support {method}"}})

    def request(self, method: str, params: dict, timeout: float) -> dict:
        rid = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise AdapterError(f"{method} timed out after {timeout} s")
            try:
                msg = self._q.get(timeout=left)
            except queue.Empty:
                raise AdapterError(f"{method} timed out after {timeout} s") from None
            if msg is None:
                raise AdapterError(f"MCP server exited (code {self.proc.poll()}) during {method}")
            if "_bad_line" in msg:
                raise AdapterError(f"MCP server wrote a non-JSON line to stdout: {msg['_bad_line']!r}")
            if "method" in msg and "id" in msg:
                self._answer_server_request(msg)
                continue
            if "method" in msg:
                continue  # notification
            if msg.get("id") != rid:
                continue  # stale response to an earlier, timed-out request
            if "error" in msg:
                err = msg["error"]
                raise AdapterError(f"{method} error {err.get('code')}: {err.get('message')}")
            return msg.get("result") or {}

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
            self.proc.wait()
        finally:
            self.log.close()


class McpStdioAdapter(Adapter):
    """Config keys (see examples/tools.example.toml):

    command      argv list; templates allowed ({repo}, {repo_path})
    cwd, env     optional; templates allowed
    tool         MCP tool name to call
    arguments    tool arguments; templates allowed ({query}, {repo_path}, {k}, ...)
    startup_timeout_s, call_timeout_s
    [result]     how to read the tool's output into hits (see base.parse_hits)
    """

    name = "mcp_stdio"

    def __init__(self, config: dict, log_dir: Path):
        super().__init__(config)
        for key in ("command", "tool"):
            if key not in config:
                raise AdapterError(f"mcp_stdio adapter needs '{key}'")
        self.log_dir = log_dir
        self.sessions: dict[str, McpSession] = {}
        self.startup: dict[str, dict] = {}
        self.result_mapping = config.get("result", {"format": "json", "items": ""})

    def describe(self) -> dict:
        info = {"adapter": self.name, "command": self.config["command"], "tool": self.config["tool"],
                "arguments": self.config.get("arguments", {}), "result": self.result_mapping,
                "sessions": self.startup}
        return info

    def _session(self, ctx: Context) -> McpSession:
        if ctx.repo_name in self.sessions:
            return self.sessions[ctx.repo_name]
        argv = [str(a) for a in fill_template(list(self.config["command"]), ctx)]
        cwd = fill_template(self.config.get("cwd"), ctx) if self.config.get("cwd") else None
        env = fill_template(dict(self.config.get("env", {})), ctx)
        roots = [{"uri": Path(ctx.repo_path).resolve().as_uri(), "name": ctx.repo_name}]
        s = McpSession(argv, cwd, env, self.log_dir / f"mcp-{ctx.repo_name}.stderr.log", roots,
                       float(self.config.get("startup_timeout_s", 60)))
        self.sessions[ctx.repo_name] = s
        self.startup[ctx.repo_name] = {"startup_ms": round(s.startup_ms, 2), "server_info": s.server_info,
                                       "protocol_version": s.protocol_version}
        return s

    def search(self, ctx: Context) -> SearchResponse:
        try:
            s = self._session(ctx)
        except AdapterError as e:
            return SearchResponse([], "", error=str(e))
        args = fill_template(dict(self.config.get("arguments", {})), ctx)
        try:
            result = s.request("tools/call", {"name": self.config["tool"], "arguments": args},
                               timeout=float(self.config.get("call_timeout_s", 120)))
        except AdapterError as e:
            if s.proc.poll() is not None:  # the server died: restart it for the next question
                s.close()
                self.sessions.pop(ctx.repo_name, None)
            return SearchResponse([], "", error=str(e))
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        structured = result.get("structuredContent")
        returned = "\n".join(texts) if texts else (json.dumps(structured, ensure_ascii=False)
                                                    if structured is not None else "")
        if result.get("isError"):
            return SearchResponse([], returned, error=f"tool returned isError: {returned[:300]}")
        mapping = self.result_mapping
        err = embedded_error(returned, structured, mapping)
        if err:
            return SearchResponse([], returned, error=err)
        try:
            hits = parse_hits(texts[0] if texts else returned,
                              structured if mapping.get("format", "json") == "json" else None,
                              mapping, ctx.repo_path)
        except AdapterError as e:
            return SearchResponse([], returned, error=str(e))
        return SearchResponse(hits, returned)

    def close(self) -> None:
        for s in self.sessions.values():
            s.close()
        self.sessions.clear()
