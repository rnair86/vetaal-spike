"""Run a command, record wall time, exit code and peak child RSS as JSON.

Usage: timed.py OUT_JSON LOG_FILE -- COMMAND...  (cwd and env are inherited)
"""
import json, resource, subprocess, sys, time

out, log = sys.argv[1], sys.argv[2]
cmd = sys.argv[sys.argv.index("--") + 1:]
t0 = time.time()
with open(log, "w") as f:
    code = subprocess.call(cmd, stdout=f, stderr=subprocess.STDOUT)
wall = time.time() - t0
rss_kib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
json.dump({"command": cmd, "exit_code": code, "wall_s": round(wall, 2), "peak_child_rss_mib": round(rss_kib / 1024, 1)},
          open(out, "w"), indent=2)
print(f"exit {code} in {wall:.1f} s")
sys.exit(code)
