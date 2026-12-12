#!/usr/bin/env python3
"""regrade.py <stageN.jsonl> <task-prefix> : re-run the (fixed) grader on the kept worktrees and rewrite the records (adds regraded=true, keeps old verdict in 'pass_before')."""
import json, subprocess, sys, os
H = os.path.dirname(os.path.abspath(__file__)); path, pre = sys.argv[1], sys.argv[2]; out = []
for l in open(path):
    r = json.loads(l)
    if r["task"].startswith(pre):
        wt = f"/mnt/c/ai_projects/.agent_worktrees/{r['task']}/{r['task_id']}"
        g = json.loads(subprocess.run(["python3", f"{H}/grade.py", r["task"], wt], capture_output=True, text=True).stdout)
        new = bool(g["pass"] and r["gate"] == "PASS")
        if new != r["pass"]: r.update(pass_before=r["pass"], regraded=True)
        r.update({"pass": new, "grader": g})
    out.append(r)
open(path, "w").write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out)); print("regraded", sum(1 for r in out if r.get("regraded")))
