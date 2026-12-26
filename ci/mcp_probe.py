"""Minimal MCP stdio client for setup checks (stdlib only).

mcp_probe.py --out DIR [--cwd DIR] [--env K=V ...] [--call TOOL --args JSON]
             [--wait TOOL --wait-field PATH --ready VALUE [--fail VALUE] --timeout S] -- COMMAND...
Writes initialize.json, tools-list.json, and call.json / wait.json when asked.
"""
import argparse, json, os, subprocess, sys, threading, time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--cwd")
ap.add_argument("--env", action="append", default=[])
ap.add_argument("--call")
ap.add_argument("--args", default="{}")
ap.add_argument("--wait")
ap.add_argument("--wait-field")
ap.add_argument("--ready")
ap.add_argument("--fail")
ap.add_argument("--timeout", type=float, default=600)
ap.add_argument("--poll", type=float, default=10)
ap.add_argument("cmd", nargs=argparse.REMAINDER)
a = ap.parse_args()
cmd = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
env = dict(os.environ); env.update(dict(kv.split("=", 1) for kv in a.env))
err = open(out / "server.stderr.log", "w")
t_start = time.time()
p = subprocess.Popen(cmd, cwd=a.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, bufsize=1)
lock = threading.Lock(); pending = {}; nid = [0]
root_uri = Path(a.cwd or os.getcwd()).resolve().as_uri()

def reader():
    for line in p.stdout:
        try:
            m = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "method" in m and "id" in m:  # server -> client request
            res = {"roots": [{"uri": root_uri, "name": "repo"}]} if m["method"] == "roots/list" else {}
            send({"jsonrpc": "2.0", "id": m["id"], "result": res})
        elif "id" in m:
            with lock:
                pending[m["id"]] = m

def send(m):
    p.stdin.write(json.dumps(m) + "\n"); p.stdin.flush()

def request(method, params, timeout=600):
    with lock:
        nid[0] += 1; i = nid[0]
    send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
    t = time.time()
    while time.time() - t < timeout:
        with lock:
            if i in pending:
                return pending.pop(i)
        if p.poll() is not None:
            raise SystemExit(f"server exited with {p.returncode}")
        time.sleep(0.05)
    raise SystemExit(f"timeout waiting for {method}")

def dig(o, path):
    for k in path.split("."):
        o = o.get(k) if isinstance(o, dict) else None
    return o

threading.Thread(target=reader, daemon=True).start()
init = request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {"roots": {}},
                              "clientInfo": {"name": "vetaal-ci-probe", "version": "1"}}, 300)
(out / "initialize.json").write_text(json.dumps(init, indent=2))
send({"jsonrpc": "2.0", "method": "notifications/initialized"})
(out / "tools-list.json").write_text(json.dumps(request("tools/list", {}), indent=2))
rc = 0
if a.wait:
    polls = []
    while True:
        r = request("tools/call", {"name": a.wait, "arguments": {}})
        txt = "".join(c.get("text", "") for c in r.get("result", {}).get("content", []))
        try:
            data = r["result"].get("structuredContent") or json.loads(txt)
        except Exception:
            data = {}
        v = dig(data, a.wait_field)
        polls.append({"t_s": round(time.time() - t_start, 1), "value": v})
        try:
            mem_avail = [l for l in open("/proc/meminfo") if l.startswith("MemAvailable")][0].split()[1]
            rss = [l for l in open(f"/proc/{p.pid}/status") if l.startswith("VmRSS")][0].split()[1]
        except Exception:
            mem_avail = rss = "?"
        prog = dig(data, "indexing.progress") or {}
        print(f"[{time.time() - t_start:7.0f}s] {a.wait_field}={v} progress={prog.get('current')}/{prog.get('total')} "
              f"chunks={dig(data, 'index.chunks')} server_rss_kib={rss} mem_available_kib={mem_avail}", flush=True)
        if v == a.ready or (a.fail and v == a.fail) or time.time() - t_start > a.timeout:
            break
        time.sleep(a.poll)
    (out / "wait.json").write_text(json.dumps({"final": data, "seconds_from_start": round(time.time() - t_start, 1),
                                               "ready": v == a.ready, "polls": polls}, indent=2))
    rc = 0 if v == a.ready else 1
if a.call:
    t = time.time()
    r = request("tools/call", {"name": a.call, "arguments": json.loads(a.args)})
    (out / "call.json").write_text(json.dumps({"latency_ms": round((time.time() - t) * 1000, 1), "response": r}, indent=2))
p.stdin.close()
try:
    p.wait(timeout=10)
except subprocess.TimeoutExpired:
    p.kill()
print(f"probe done -> {out}")
sys.exit(rc)
