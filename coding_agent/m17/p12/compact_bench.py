#!/usr/bin/env python3
"""compact_bench.py -- P1-3 step 3 fallback: pi-local built-in compaction OFF-vs-ON (trigger lowered to ~6k tokens), 3 D4 tasks x 3 runs per arm,
same engine (whatever is loaded; no switching).  Tokens come from the Sidecar trace (llama.cpp timings): input = prompt_n + cache_n per request."""
import json, os, re, subprocess, sys, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); D4 = HERE + "/../d4/bench"
TASKS = ["t1_multifile_bug", "t3_refactor", "t5_big_file"]; RUNS = int(os.environ.get("RUNS", "3")); WT = "/mnt/c/ai_projects/.agent_worktrees"
OUT = HERE + "/evidence/" + os.environ.get("OUTNAME", "compact_bench.jsonl"); tasks = json.load(open(D4 + "/tasks.json"))
def api(p): return json.load(urllib.request.urlopen("http://127.0.0.1:8083" + p, timeout=10))
def tokens(t0):
    agg = {"requests": 0, "input_total": 0, "new_prefill": 0, "cached": 0, "output": 0, "sessions": 0}
    for s in api("/api/sessions")["sessions"]:
        if s["t_first"] < t0 - 1 or not s["cli"].startswith("pi "): continue
        agg["sessions"] += 1
        for t in api("/api/session/" + s["sid"])["turn_list"]:
            u = t.get("usage") or {}; p, c = u.get("prompt") or 0, u.get("cached") or 0
            agg["requests"] += 1; agg["new_prefill"] += p; agg["cached"] += c; agg["input_total"] += p + c; agg["output"] += u.get("completion") or 0
    return agg
done = set()
if os.path.exists(OUT):
    for l in open(OUT): r = json.loads(l); done.add((r["arm"], r["task"], r["run"]))
for run in range(1, RUNS + 1):
    for t in TASKS:
        for arm in os.environ.get("ARMS", "ctrl,comp").split(","):
            if (arm, t, run) in done: continue
            repo = f"/mnt/c/ai_projects/m17_bench_p12/{arm}/{t}"; tid = f"m17p12-cmp-{arm}-{t.split('_')[0]}-r{run}-{time.strftime('%H%M%S')}"; wt = f"{WT}/{t}/{tid}"
            t0 = time.time()
            p = subprocess.run(["code-run", "pi-local", repo, tasks[t]["text"], "--task-id", tid, "--timeout", "900", "--profile", "coding"], capture_output=True, text=True, timeout=1200)
            dur = time.time() - t0; subprocess.run(["pkill", "-9", "-f", wt], capture_output=True)
            gate = re.search(r"\[agent-gate\] (PASS|FAIL)", p.stdout + p.stderr)
            g = {"pass": False, "detail": "no worktree"}
            if os.path.isdir(wt):
                gp = subprocess.run(["python3", D4 + "/grade.py", t, wt], capture_output=True, text=True)
                try: g = json.loads(gp.stdout)
                except ValueError: g = {"pass": False, "detail": "grader unreadable"}
            raw = ""
            for f in __import__("glob").glob(f"{WT}/{t}/.agent/{tid}/attempt_*/raw_stdout.txt"): raw += open(f, errors="replace").read()
            rec = {"arm": arm, "task": t, "run": run, "pass": bool(g["pass"] and gate and gate.group(1) == "PASS"), "grader": g, "seconds": round(dur, 1),
                   "compactions": len(re.findall(r'"type":\s*"compaction_end"', raw)), "compaction_starts": len(re.findall(r'"type":\s*"compaction_start"', raw)), "tokens": tokens(t0), "task_id": tid, "engine": open(os.path.expanduser("~/.local/state/ai-llm/last_profile")).read().strip() if os.path.exists(os.path.expanduser("~/.local/state/ai-llm/last_profile")) else "?"}
            open(OUT, "a").write(json.dumps(rec, ensure_ascii=False) + "\n"); print(json.dumps(rec, ensure_ascii=False), flush=True)
