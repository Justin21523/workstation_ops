#!/usr/bin/env python3
"""code-run <cli> <repo> "<task>" [--task-id ID] [--check CMD] [--timeout S] [--profile coding|interactive|desktop|create]
Host-side runner: git worktree isolation + baseline + CLI run + agent-gate.
(Named code-run: ~/.local/bin/agent-run is the Phase 1-A sandbox command and is NOT touched.)
<cli> = opencode | pi-local | hermes-local | claude-local | omp-local | path to an executable script (called as: script "<task>")."""
import argparse, json, os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import gatelib as G


def cli_cmd(cli, prompt, wt, usage, profile="coding"):
    if cli == "opencode":  # B1b: --agent <profile> selects the MCP tool set (agents defined in opencode.json)
        return ["opencode", "run", "--attach", "http://127.0.0.1:4096", "--agent", profile, "--dir", wt, "--format", "json", prompt]
    if cli == "pi-local": return ["pi-local", "--mode", "json", "-p", "--no-session", prompt]
    if cli == "omp-local": return ["omp-local", "-p", "--no-session", "--mode", "json", prompt]
    if cli == "hermes-local": return ["hermes-local", "-z", prompt, "--usage-file", usage]
    if cli == "claude-local":   # B2a fix: allow the MCP servers of the chosen profile (otherwise claude blocks every MCP call)
        allow = {"coding": ["mcp__knowledge"], "interactive": ["mcp__knowledge", "mcp__web-read"],
                 "desktop": ["mcp__knowledge", "mcp__web-read", "mcp__kwin"], "create": ["mcp__knowledge", "mcp__create"]}[profile]
        return ["claude-local", "-p", prompt, "--output-format", "stream-json", "--verbose",
                "--permission-mode", "acceptEdits", "--allowedTools", ",".join(["Bash"] + allow)]
    if os.path.isfile(cli) and os.access(cli, os.X_OK): return [os.path.realpath(cli), prompt]
    sys.exit(f"unknown cli: {cli}")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("cli"); ap.add_argument("repo"); ap.add_argument("task")
    ap.add_argument("--task-id"); ap.add_argument("--check"); ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--profile", choices=["coding", "interactive", "desktop", "create"], default="coding", help="MCP tool profile (default coding = knowledge only)")
    a = ap.parse_args()
    repo = os.path.realpath(a.repo); name = os.path.basename(repo)
    tid = a.task_id or time.strftime("task-%Y%m%d-%H%M%S")
    root = f"{G.WT_ROOT}/{name}"; wt = f"{root}/{tid}"; ad = f"{root}/.agent/{tid}"
    os.makedirs(ad, exist_ok=True)
    state = json.load(open(f"{root}/.agent/state.json")) if os.path.exists(f"{root}/.agent/state.json") else {}
    results = state.get(tid, {}).get("results", {})
    attempt = len(results) + 1
    if results and "PASS" in results.values():
        sys.exit(f"task-id {tid} 已有 PASS 結果與保留分支，請換新 task-id")
    if os.path.exists(wt):  # previous FAIL attempt: its diff/gate are archived under .agent/<id>/attempt_N; recreate fresh
        G.sh(f"git -C {repo} worktree remove --force {wt}")
        shutil.rmtree(wt, ignore_errors=True)
    G.sh(f"git -C {repo} worktree prune")
    p = G.sh(["git", "-C", repo, "worktree", "add", "-B", f"agent/{tid}", wt, "HEAD"])
    if p.returncode: sys.exit("worktree add failed: " + p.stderr)
    # baseline
    snap = G.snapshot(repo)
    clean = G.clean_copy(wt, f"{ad}/clean_base")
    tests = G.run_tests(clean); shutil.rmtree(clean, ignore_errors=True)
    base = {"task_id": tid, "attempt": attempt, "repo": repo, "wt": wt, "task": a.task, "check": a.check, "snapshot": snap,
            "tests": tests, "test_files": G.baseline_tests(wt), "base_commit": G.sh(f"git -C {wt} rev-parse HEAD").stdout.strip(),
            "cli": a.cli, "started": time.strftime("%F %T")}
    json.dump(base, open(f"{ad}/baseline.json", "w"), ensure_ascii=False, indent=1)
    adir = f"{ad}/attempt_{attempt}"; os.makedirs(adir, exist_ok=True)
    cmd = cli_cmd(a.cli, a.task, wt, f"{adir}/hermes_usage.json", a.profile)
    t0 = time.time()
    env = dict(os.environ, CI="1", PWD=wt, MCP_PROFILE=a.profile)
    if a.cli == "opencode":  # server needs Basic auth: load the password into the child env only (never logged/printed)
        for l in open(os.path.expanduser("~/.config/opencode/server.env")):
            if l.startswith("OPENCODE_SERVER_PASSWORD="): env["OPENCODE_SERVER_PASSWORD"] = l.split("=", 1)[1].strip().strip("'\"")
        if "OPENCODE_SERVER_PASSWORD" not in env: sys.exit("opencode: no OPENCODE_SERVER_PASSWORD in server.env")
    try:
        r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, timeout=a.timeout, env=env, stdin=subprocess.DEVNULL)
        out, err, rc = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as ex:
        out = (ex.stdout.decode() if isinstance(ex.stdout, bytes) else ex.stdout) or ""; err = "TIMEOUT"; rc = -9
    open(f"{adir}/raw_stdout.txt", "w").write(out); open(f"{adir}/raw_stderr.txt", "w").write(err)
    json.dump({"cmd": cmd, "profile": a.profile, "rc": rc, "seconds": round(time.time() - t0, 1)}, open(f"{adir}/run.json", "w"), indent=1)
    print(f"[code-run] {a.cli} rc={rc} {time.time()-t0:.0f}s attempt={attempt} worktree={wt}")
    sys.exit(subprocess.run([os.path.join(os.path.dirname(os.path.realpath(__file__)), "agent-gate"), wt]).returncode)


main()
