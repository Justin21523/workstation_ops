#!/usr/bin/env python3
"""F1-F7 watcher: snapshot local facts at every Discord inbound message and reply."""
import json, os, subprocess, sys, time
M = "/mnt/c/ai_projects/workstation_ops/m13/m13_4/evidence"
LOG = os.path.expanduser("~/.hermes/logs/gateway.log")
need, offset = int(sys.argv[1]), int(sys.argv[2])
def sh(c):
    return subprocess.run(["bash", "-c", c], capture_output=True, text=True, timeout=60).stdout.strip()
def snap(kind, line):
    s = {"kind": kind, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "log": line[:260],
         "ai_llm": sh("ai-llm status 2>/dev/null | head -1"), "memavail": sh("grep ^MemAvailable /proc/meminfo"),
         "m13_count": sh("ls -1d ~/Downloads/m13* | wc -l"), "test_w2": os.path.exists("/mnt/c/ai_projects/agent_work/test_w2.txt"),
         "jobs_running": sh("systemctl --user list-units 'agent-job-*' --no-legend --plain | awk '{print $1}'"),
         "memory_events": sh("cat /sys/fs/cgroup$(systemctl --user show hermes-gateway -p ControlGroup --value)/memory.events | tr '\\n' ' '"),
         "gateway_mem": sh("systemctl --user show hermes-gateway -p MemoryCurrent -p MemoryPeak -p NRestarts | tr '\\n' ' '")}
    with open(f"{M}/F_snapshots.jsonl", "a") as f:
        f.write(json.dumps(s, ensure_ascii=False) + "\n")
seen, replies, t0 = offset, 0, time.time()
while replies < need and time.time() - t0 < 3500:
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
