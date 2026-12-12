#!/usr/bin/env python3
"""bench_run.py --stage 1|2 --cli <name> --engine fast|iq3s [--runs N] [--tasks t1,t2]  -> appends to results/stageN.jsonl (resumable).
One run = code-run <cli> <bench repo> <task> (git worktree + agent-gate) + hidden grader.  A run passes only if agent-gate says PASS AND the grader passes."""
import argparse, glob, json, os, re, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); RES = f"{HERE}/../results"; os.makedirs(RES, exist_ok=True)
REPOS = "/mnt/c/ai_projects/m17_bench"; WT = "/mnt/c/ai_projects/.agent_worktrees"
CLI = {"opencode1": "opencode", "opencode2": "/mnt/c/ai_tools/opencode2/code-run-opencode2", "pi-local": "pi-local", "pi-next": "/mnt/c/ai_tools/pi-next/code-run-pi-next", "omp-local": "omp-local", "hermes-local": "hermes-local", "claude-local": "claude-local"}
ERR = re.compile(r'"(?:is_error|isError)"\s*:\s*true|"status"\s*:\s*"error"')
def sidecar_log(): return f"/mnt/c/ai_tools/ai-llm/sidecar/logs/{time.strftime('%Y%m%d')}.jsonl"
def nlines(p):
    try: return sum(1 for _ in open(p))
    except FileNotFoundError: return 0
def count_requests(p, n0):
    n = 0
    try:
        for i, l in enumerate(open(p)):
            if i < n0: continue
            try: r = json.loads(l)
            except ValueError: continue
            if r.get("path", "").endswith("/chat/completions") and "req_bytes" in r and not r.get("passthrough"): n += 1
            elif r.get("passthrough") and "/messages" in r.get("path", "") and "count_tokens" not in r["path"]: n += 1
    except FileNotFoundError: pass
    return n
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--stage", type=int, required=True); ap.add_argument("--cli", required=True); ap.add_argument("--engine", required=True)
    ap.add_argument("--runs", type=int, default=1); ap.add_argument("--tasks"); a = ap.parse_args()
    tasks = json.load(open(f"{HERE}/tasks.json")); out = f"{RES}/stage{a.stage}.jsonl"
    done = set()
    if os.path.exists(out):
        for l in open(out): r = json.loads(l); done.add((r["cli"], r["task"], r["run"]))
    names = [t for t in tasks if tasks[t]["engine"] == a.engine and (not a.tasks or t.split("_")[0] in a.tasks.split(","))]
    for t in names:
        for run in range(1, a.runs + 1):
            if (a.cli, t, run) in done: continue
            tid = f"m17d4-s{a.stage}-{a.cli}-{t.split('_')[0]}-r{run}-{time.strftime('%H%M%S')}"; repo = f"{REPOS}/{t}"
            n0 = nlines(sidecar_log()); sp = sidecar_log(); t0 = time.time()
            cmd = ["code-run", CLI[a.cli], repo, tasks[t]["text"], "--task-id", tid, "--timeout", str(tasks[t]["timeout"]), "--profile", "coding"]
            try: p = subprocess.run(cmd, capture_output=True, text=True, timeout=tasks[t]["timeout"] + 240)
            except subprocess.TimeoutExpired as ex: p = None
            dur = time.time() - t0; wt = f"{WT}/{t}/{tid}"
            subprocess.run(["pkill", "-9", "-f", wt], capture_output=True)      # strays of the run we just made (only processes whose args mention this worktree)
            out_s = (p.stdout if p else "") + (p.stderr if p else "")
            gate = re.search(r"\[agent-gate\] (PASS|FAIL)", out_s); rc = re.search(r"rc=(-?\d+)", out_s)
            stuck = (p is None) or (rc and rc.group(1) == "-9") or "TIMEOUT" in out_s
            g = {"pass": False, "detail": "no worktree"}
            if os.path.isdir(wt):
                gp = subprocess.run(["python3", f"{HERE}/grade.py", t, wt], capture_output=True, text=True)
                try: g = json.loads(gp.stdout)
                except ValueError: g = {"pass": False, "detail": "grader output unreadable: " + gp.stderr[-200:]}
            raw = ""
            for f in glob.glob(f"{WT}/{t}/.agent/{tid}/attempt_*/raw_stdout.txt"): raw += open(f, errors="replace").read()
            tool_err = None if a.cli == "hermes-local" else len(ERR.findall(raw))
            rec = {"stage": a.stage, "cli": a.cli, "task": t, "run": run, "engine": a.engine, "pass": bool(g["pass"] and gate and gate.group(1) == "PASS"), "gate": gate.group(1) if gate else None,
                   "grader": g, "seconds": round(dur, 1), "requests": count_requests(sp, n0), "tool_errors": tool_err, "stuck": bool(stuck), "task_id": tid, "ts": time.strftime("%F %T")}
            open(out, "a").write(json.dumps(rec, ensure_ascii=False) + "\n"); print(json.dumps(rec, ensure_ascii=False), flush=True)
main()
