"""A tiny MCP server over stdio for tests. Standard library only.

Tool "search": asks the client for roots/list on the first call, then returns canned
chunks as JSON text (and structuredContent). Query "crash" exits mid-call; query
"fail" returns isError. It logs to stderr, never to stdout.
"""

import json
import sys

CANNED = {
    "evaluate": [
        {"rel_path": "src/main.rs", "start_line": 5, "end_line": 9, "symbol_name": "main"},
        {"rel_path": "src/policy.rs", "start_line": 6, "end_line": 13, "symbol_name": "PolicyEngine::evaluate"},
    ],
    "headers": [
        {"rel_path": "src/auth.rs", "start_line": 2, "end_line": 5, "symbol_name": "parse_auth_header"},
    ],
}

roots_seen = None
next_id = 1000


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)


def ask_roots():
    global next_id
    rid = next_id
    next_id += 1
    send({"jsonrpc": "2.0", "id": rid, "method": "roots/list"})
    send({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "hi"}})
    while True:
        msg = read()
        if msg.get("id") == rid and "result" in msg:
            return msg["result"]["roots"]


def main():
    global roots_seen
    print("fake server starting", file=sys.stderr, flush=True)
    while True:
        msg = read()
        method = msg.get("method")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": msg["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-search", "version": "9.9.9"}}})
        elif method == "notifications/initialized":
            pass
        elif method == "tools/call":
            args = msg["params"]["arguments"]
            q = args.get("query", "")
            if roots_seen is None:
                roots_seen = ask_roots()
            if "crash" in q:
                sys.exit(3)
            if "fail" in q:
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                    "isError": True, "content": [{"type": "text", "text": "index not ready"}]}})
                continue
            key = next((k for k in CANNED if k in q), None)
            chunks = CANNED.get(key, [])
            payload = {"project": args.get("projectPath"), "topK": args.get("topK"),
                       "roots": roots_seen, "chunks": chunks}
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {
                "content": [{"type": "text", "text": json.dumps(payload)}],
                "structuredContent": payload}})
        elif "id" in msg:
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "no"}})


if __name__ == "__main__":
    main()
