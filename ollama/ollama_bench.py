#!/usr/bin/env python3
"""Measure Ollama /api/embed latency for Vetaal (Job 1.2). Standard library only.

Runs on Windows, macOS and Linux with Python 3.8+:
    python3 ollama_bench.py                       # macOS / Linux
    py ollama_bench.py                            # Windows
    python3 ollama_bench.py --code-dir ~/src/some-repo   # use real code for the batch test

What it measures:
  1. The exact HTTP response from /api/embed when the model is not pulled (if it isn't).
  2. Cold query latency: model unloaded first (keep_alive=0), then one query. Repeated --cold-runs times.
  3. Warm query latency: --warm-runs single queries with the model loaded. p50 / p95 / max.
  4. Batch throughput: documents per second for each --batch-sizes value.
  5. Share of cold and warm queries over --timeout-ms (default 800, the design's value).

Results print to the screen and are saved as JSON next to the script (or --out).
It never pulls a model. If the model is missing it records the response and stops.
"""
import argparse, json, os, platform, statistics, subprocess, sys, time, urllib.error, urllib.request

def req(host, path, body=None, timeout=300):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(host + path, data=data, method="POST" if body is not None else "GET",
                               headers={"Content-Type": "application/json"})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read(); status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read(); status = e.code
    ms = (time.perf_counter() - t) * 1000
    try:
        js = json.loads(raw)
    except ValueError:
        js = None
    return status, raw.decode(errors="replace"), js, ms

def pct(xs, p):
    xs = sorted(xs)
    if not xs: return None
    k = (len(xs) - 1) * p; f = int(k); c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)

def summary(xs):
    return {"n": len(xs), "p50_ms": round(pct(xs, .5), 1), "p95_ms": round(pct(xs, .95), 1),
            "min_ms": round(min(xs), 1), "max_ms": round(max(xs), 1)} if xs else None

def cpu_name():
    try:
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
        if sys.platform.startswith("win"):
            out = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"], capture_output=True, text=True).stdout
            return out.strip()
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"): return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor()

def is_loaded(host, model):
    s, _, js, _ = req(host, "/api/ps")
    if s != 200 or not js: return None
    for m in js.get("models", []):
        if m.get("name", "").split(":")[0] == model.split(":")[0]:
            return m
    return False

def unload(host, model):
    req(host, "/api/generate", {"model": model, "keep_alive": 0})   # documented way to unload
    for _ in range(100):
        if not is_loaded(host, model): return True
        time.sleep(0.1)
    return False

QUERIES = ["where is the auth header parsed", "how are worker threads woken up", "retry with exponential backoff",
           "parse command line flags", "what stops two sessions doing the same work", "open a sqlite database in wal mode",
           "convert glob to regex", "timer wheel expiry", "split camelCase identifiers", "read config from environment"]

def documents(code_dir, n):
    docs = []
    if code_dir:
        exts = (".rs", ".cs", ".ts", ".py", ".go", ".js", ".java", ".c", ".cpp", ".h")
        for root, dirs, files in os.walk(os.path.expanduser(code_dir)):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "target", "bin", "obj", "vendor")]
            for f in sorted(files):
                if not f.endswith(exts): continue
                p = os.path.join(root, f)
                try:
                    lines = open(p, encoding="utf-8").read().split("\n")
                except (UnicodeDecodeError, OSError):
                    continue
                for i in range(0, len(lines), 60):        # ~60-line chunks, similar to AST chunk sizes
                    body = "\n".join(lines[i:i + 60]).strip()
                    if len(body) < 200: continue
                    rel = os.path.relpath(p, code_dir).replace(os.sep, "/")
                    docs.append(f"search_document: File: {rel} | Symbol: chunk_{i}\n{body[:7000]}")
                    if len(docs) >= n: return docs
    i = 0
    while len(docs) < n:                                  # synthetic fallback, ~1.2 KB each
        body = "\n".join(f"    let value_{i}_{j} = compute_something(input_{j}, &config.option_{j % 7})?;" for j in range(16))
        docs.append(f"search_document: File: src/gen_{i}.rs | Symbol: generated_{i}\nfn generated_{i}(config: &Config) -> Result<()> {{\n{body}\n    Ok(())\n}}")
        i += 1
    return docs

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
    ap.add_argument("--model", default="nomic-embed-text")
    ap.add_argument("--cold-runs", type=int, default=5)
    ap.add_argument("--warm-runs", type=int, default=50)
    ap.add_argument("--batch-sizes", default="1,8,32,64")
    ap.add_argument("--batch-docs", type=int, default=256, help="documents embedded per batch size")
    ap.add_argument("--code-dir", help="folder of real code to use for the batch test")
    ap.add_argument("--timeout-ms", type=float, default=800)
    ap.add_argument("--keep-alive", default="5m")
    ap.add_argument("--out")
    a = ap.parse_args()
    host = a.host if a.host.startswith("http") else "http://" + a.host
    res = {"when_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "host": host, "model": a.model,
           "machine": {"os": platform.platform(), "cpu": cpu_name(), "logical_cpus": os.cpu_count(), "python": platform.python_version()}}
    try:
        s, raw, js, _ = req(host, "/api/version", timeout=5)
    except Exception as e:
        print(f"Ollama is not reachable at {host}: {e}"); res["error"] = f"unreachable: {e}"; save(a, res); return 2
    res["ollama_version"] = (js or {}).get("version")
    print(f"Ollama {res['ollama_version']} at {host} | {res['machine']['os']} | {res['machine']['cpu']} | {os.cpu_count()} logical CPUs")

    s, raw, js, ms = req(host, "/api/embed", {"model": a.model, "input": "search_query: hello", "keep_alive": a.keep_alive})
    if s != 200:
        res["model_missing_response"] = {"status": s, "body": raw, "ms": round(ms, 2)}
        print(f"\nModel not available. /api/embed returned HTTP {s} in {ms:.1f} ms:\n  {raw}\nRun: ollama pull {a.model}")
        save(a, res); return 1
    res["dimensions"] = len(js["embeddings"][0])

    # cold
    cold, cold_load = [], []
    for i in range(a.cold_runs):
        if not unload(host, a.model):
            print("  warning: model still shows as loaded after unload request")
        s, raw, js, ms = req(host, "/api/embed", {"model": a.model, "input": "search_query: " + QUERIES[i % len(QUERIES)], "keep_alive": a.keep_alive})
        cold.append(ms); cold_load.append(js.get("load_duration", 0) / 1e6 if js else None)
        print(f"  cold {i+1}/{a.cold_runs}: {ms:.0f} ms (Ollama load_duration {cold_load[-1]:.0f} ms)")
    # warm
    req(host, "/api/embed", {"model": a.model, "input": "search_query: warm up", "keep_alive": a.keep_alive})
    warm = []
    for i in range(a.warm_runs):
        s, raw, js, ms = req(host, "/api/embed", {"model": a.model, "input": "search_query: " + QUERIES[i % len(QUERIES)] + f" {i}", "keep_alive": a.keep_alive})
        warm.append(ms)
    ps = is_loaded(host, a.model)
    res["loaded_model"] = {k: ps.get(k) for k in ("name", "size", "size_vram")} if ps else None
    res["cold"] = summary(cold); res["cold"]["ollama_load_ms"] = [round(x, 1) for x in cold_load if x is not None]
    res["warm"] = summary(warm)
    res["over_timeout"] = {"timeout_ms": a.timeout_ms, "cold": sum(x > a.timeout_ms for x in cold), "cold_n": len(cold),
                           "warm": sum(x > a.timeout_ms for x in warm), "warm_n": len(warm)}
    print(f"\nQuery latency (client wall time, includes HTTP):")
    print(f"  cold: p50 {res['cold']['p50_ms']} ms, p95 {res['cold']['p95_ms']} ms, max {res['cold']['max_ms']} ms (n={len(cold)})")
    print(f"  warm: p50 {res['warm']['p50_ms']} ms, p95 {res['warm']['p95_ms']} ms, max {res['warm']['max_ms']} ms (n={len(warm)})")
    print(f"  over {a.timeout_ms:.0f} ms: cold {res['over_timeout']['cold']}/{len(cold)}, warm {res['over_timeout']['warm']}/{len(warm)}")

    # batch throughput
    docs = documents(a.code_dir, a.batch_docs)
    res["batch_docs_avg_bytes"] = round(statistics.mean(len(d.encode()) for d in docs))
    res["batch"] = []
    print(f"\nBatch throughput ({len(docs)} documents, avg {res['batch_docs_avg_bytes']} bytes, source: {a.code_dir or 'synthetic'}):")
    for bs in [int(x) for x in a.batch_sizes.split(",")]:
        t = time.perf_counter(); per = []; errors = 0
        for i in range(0, len(docs), bs):
            s, raw, js, ms = req(host, "/api/embed", {"model": a.model, "input": docs[i:i + bs], "keep_alive": a.keep_alive})
            if s != 200: errors += 1; print(f"  batch {bs}: HTTP {s} {raw[:200]}")
            per.append(ms)
        total = time.perf_counter() - t
        row = {"batch_size": bs, "docs_per_s": round(len(docs) / total, 1), "batch_ms": summary(per), "errors": errors}
        res["batch"].append(row)
        print(f"  batch {bs:>3}: {row['docs_per_s']} docs/s, p50 {row['batch_ms']['p50_ms']} ms per request, errors {errors}")
    save(a, res); return 0

def save(a, res):
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), f"ollama-bench-{platform.system().lower()}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(out, "w") as f: json.dump(res, f, indent=2)
    print(f"\nSaved {out}")

if __name__ == "__main__":
    sys.exit(main())
