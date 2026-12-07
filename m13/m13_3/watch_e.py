#!/usr/bin/env python3
"""E1-E4 watcher: on every Discord inbound message and reply, snapshot the same facts by running commands directly."""
import json, os, subprocess, sys, time
M = "/mnt/c/ai_projects/workstation_ops/m13/m13_3/evidence"
LOG = os.path.expanduser("~/.hermes/logs/gateway.log")
need, offset = int(sys.argv[1]), int(sys.argv[2])
def sh(c):
    return subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=60).stdout
def snap(kind, line):
    s = {"kind": kind, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "log": line[:300],
         "ai_llm_status": sh("ai-llm status | head -2"), "free_g": sh("free -g"),
         "meminfo": sh("grep -E '^(MemAvailable|SwapTotal|SwapFree):' /proc/meminfo"),
         "h3_queue": sh("curl -s -m 8 http://127.0.0.1:8000/api/v1/pipeline/queue"),
         "comfy_queue": sh("curl -s -m 8 http://127.0.0.1:8188/queue | head -c 2000")}
    with open(f"{M}/E_direct_snapshots.jsonl", "a") as f:
        f.write(json.dumps(s, ensure_ascii=False) + "\n")
seen, replies, t0 = offset, 0, time.time()
while replies < need and time.time() - t0 < 3600:
    with open(LOG, errors="replace") as f:
        lines = f.read().splitlines()
    for line in lines[seen:]:
        if "inbound message: platform=discord" in line:
            snap("inbound", line)
        elif "response ready: platform=discord" in line:
            snap("reply", line); replies += 1
    seen = len(lines)
    time.sleep(1)
print("replies", replies, "of", need)
