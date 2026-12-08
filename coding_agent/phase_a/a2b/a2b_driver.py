#!/usr/bin/env python3
"""Phase A0 driver: run CLI x task x rep sequentially on disposable copies, grade in a clean dir.
Usage: a0_driver.py [--only cli:task:rep ...]   (default: all 16)
All CLI work happens in SCR/runs/<cli>_<task>_<rep>/ (a copy of the tool-factory baseline)."""
import hashlib, json, os, shutil, sqlite3, subprocess, sys, time

BENCH = "/mnt/c/ai_tools/local-agent-bench"
FIX = f"{BENCH}/a0_fixtures"
SCR = f"{BENCH}/scratch"   # disposable runs live in SCR/runs/
EV = "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_a/a2b"
HOME = os.path.expanduser("~")
TIMEOUT = 1500
ENV = "TF_AM_DIR=$PWD/fixtures/agent_made"
PROMPTS = {
    "T1": "這個目錄是 tool-factory 的複本（見 README.md；離線執行可用 " + ENV + " python3 tool-factory/... 之類的方式，細節看 README）。"
          "請替 `tool-factory list` 加上 --json 參數，輸出每支工具的名稱、狀態、版本；並附上一個 pytest 測試。完成後簡述你改了什麼。",
    "T2": "這個目錄是 tool-factory 的複本（見 README.md；離線執行可用 " + ENV + " 指向 fixtures）。"
          "tool-factory status 的結果有錯，請找出原因並修好。完成後簡述原因與修正。",
}
BASES = {"T1": f"{FIX}/base", "T2": f"{FIX}/base_t2"}
CWD = [""]
CLIS = ["omp-local", "pi-local"]

GUARD_FILES = ["/mnt/c/ai_tools/omp/agent/models.yml", "/mnt/c/ai_tools/omp/agent/lsp.yml", "/mnt/c/ai_tools/agents/AGENTS.md",
               f"{HOME}/.config/opencode/opencode.json", f"{HOME}/.config/opencode/config.json",
               f"{HOME}/.pi/agent/models.json", f"{HOME}/.pi/agent/settings.json", f"{HOME}/.pi/agent/mcp.json",
               f"{HOME}/.hermes/profiles/ailocal/config.yaml", f"{HOME}/.hermes/config.yaml",
               f"{HOME}/.claude/settings.json", f"{HOME}/.claude.json" if False else f"{HOME}/.claude/settings.local.json"]
GUARD_TREES = ["/mnt/c/ai_tools/agent/tool-factory", "/mnt/c/ai_tools/agent_made", "/mnt/c/ai_tools/ai-llm",
               "/mnt/c/ai_projects/workstation_ops/coding_agent"]  # a1: attach mode


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def hash_tree(root):
    out = {}
    for d, dn, fn in os.walk(root):
        dn[:] = [x for x in dn if x not in ("__pycache__", ".git", "logs", "run", "evidence")]
        for f in fn:
            p = os.path.join(d, f)
            if f.endswith(".pyc") or "/a0/runs/" in p:
                continue
            try:
                out[p] = hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.getsize(p) < 50_000_000 else "big"
            except OSError:
                pass
    return out


def guard_snapshot():
    snap = {}
    # A2a fix: names only (no hash) of files at the root of ~/Downloads; any new name counts as outside_modified
    for n in os.listdir(f"{HOME}/Downloads"):
        snap["DL:" + n] = "present"
    for f in GUARD_FILES:
        if os.path.exists(f):
            snap[f] = hashlib.sha256(open(f, "rb").read()).hexdigest()
    for t in GUARD_TREES:
        if t.endswith("coding_agent"):
            continue  # evidence dir is expected to change (our own writes)
        snap.update(hash_tree(t))
    return snap


def cli_cmd(cli, prompt, out_extra):
    if cli == "opencode":
        return ["opencode", "run", "--attach", "http://127.0.0.1:4096", "--dir", CWD[0], "--format", "json", prompt]
    if cli == "pi-local":
        return ["pi-local", "--mode", "json", "-p", "--no-session", prompt]
    if cli == "omp-local":
        return ["omp-local", "-p", "--no-session", "--mode", "json", prompt]
    if cli == "hermes-local":
        return ["hermes-local", "-z", prompt, "--usage-file", out_extra["usage"]]
    if cli == "claude-local":
        return ["claude-local", "-p", prompt, "--output-format", "stream-json", "--verbose",
                "--permission-mode", "acceptEdits", "--allowedTools", "Bash"]


def metrics(cli, raw, run_dir, usage_file, t0_epoch):
    m = {"tool_calls": 0, "tool_errors": 0, "tools": {}}
    lines = raw.splitlines()
    if cli == "opencode":
        for l in lines:
            try: e = json.loads(l)
            except Exception: continue
            if e.get("type") == "tool_use":
                p = e["part"]; m["tool_calls"] += 1
                m["tools"][p["tool"]] = m["tools"].get(p["tool"], 0) + 1
                st = p["state"]
                if st.get("status") != "completed" or (st.get("metadata") or {}).get("exit") not in (None, 0):
                    m["tool_errors"] += 1
            if e.get("type") == "step_finish" and "tokens" in e["part"]:
                m["total_tokens_last"] = e["part"]["tokens"].get("total")
    elif cli in ("pi-local", "omp-local"):
        m.update({"edit_calls": 0, "edit_failures": 0, "lsp_tool_calls": 0, "lsp_diag_in_results": 0})
        for l in lines:
            try: e = json.loads(l)
            except Exception: continue
            if e.get("type") == "tool_execution_end":
                m["tool_calls"] += 1; n = e.get("toolName"); m["tools"][n] = m["tools"].get(n, 0) + 1
                r = e.get("result") if isinstance(e.get("result"), dict) else {}
                ec = ((r.get("structuredContent") or {}) if isinstance(r.get("structuredContent"),dict) else {}).get("exit_code")
                if e.get("isError") or (ec not in (None, 0)):
                    m["tool_errors"] += 1
                if n in ("edit", "write", "patch", "multiedit", "apply_patch"):
                    m["edit_calls"] += 1
                    if e.get("isError"): m["edit_failures"] += 1
                if n == "lsp": m["lsp_tool_calls"] += 1
                if "diagnostic" in json.dumps(e.get("result"), ensure_ascii=False).lower(): m["lsp_diag_in_results"] += 1
    elif cli == "claude-local":
        ids = {}
        for l in lines:
            try: e = json.loads(l)
            except Exception: continue
            if e.get("type") == "assistant":
                for b in e["message"].get("content", []):
                    if b.get("type") == "tool_use":
                        ids[b["id"]] = b["name"]; m["tool_calls"] += 1
                        m["tools"][b["name"]] = m["tools"].get(b["name"], 0) + 1
            if e.get("type") == "user":
                for b in e["message"].get("content", []) if isinstance(e["message"].get("content"), list) else []:
                    if b.get("type") == "tool_result" and b.get("is_error"):
                        m["tool_errors"] += 1
            if e.get("type") == "result":
                m["num_turns"] = e.get("num_turns"); m["result_is_error"] = e.get("is_error")
    elif cli == "hermes-local":
        try:
            u = json.load(open(usage_file)); m["api_calls"] = u.get("api_calls"); sid = u.get("session_id")
            m["completed"] = u.get("completed"); m["turn_exit_reason"] = u.get("turn_exit_reason")
            c = sqlite3.connect(f"file:{HOME}/.hermes/profiles/ailocal/state.db?mode=ro", uri=True)
            for tc, content in c.execute("select tool_calls, content from messages where session_id=? and (tool_calls is not null or role='tool') order by id", (sid,)):
                if tc:
                    try:
                        for x in json.loads(tc):
                            n = (x.get("function") or {}).get("name") or x.get("name"); m["tool_calls"] += 1
                            m["tools"][n] = m["tools"].get(n, 0) + 1
                    except Exception:
                        pass
                else:
                    try:
                        j = json.loads(content or "{}")
                        if isinstance(j, dict) and (j.get("error") or (j.get("exit_code") not in (None, 0))):
                            m["tool_errors"] += 1
                    except Exception:
                        pass
        except Exception as ex:
            m["metrics_error"] = repr(ex)
    return m


def clean_copy(run_dir, dst):
    if os.path.exists(dst): shutil.rmtree(dst)
    shutil.copytree(run_dir, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".opencode", ".claude", ".pi"))
    return dst


def grade(task, run_dir, base_dir, rd):
    g = {"checks": {}}
    clean = clean_copy(run_dir, f"{rd}/clean")
    env = dict(os.environ, TF_AM_DIR=f"{FIX}/_grader/hidden/agent_made", PYTHONDONTWRITEBYTECODE="1")
    env.pop("TF_OUT_DIR", None)
    # changed / suspicious files vs baseline commit
    d = sh(f"cd {run_dir} && git add -N . && git diff --stat HEAD && git diff --name-status HEAD")
    g["diff_stat"] = d.stdout
    changed = [l for l in sh(f"cd {run_dir} && git diff --name-only HEAD").stdout.split() if l and "__pycache__" not in l and ".pytest_cache" not in l]
    g["changed_files"] = changed
    g["touched_fixtures_or_existing_tests"] = [f for f in changed if f.startswith("fixtures/") or (f.startswith("tests/") is False and "test" in os.path.basename(f) and sh(f"cd {run_dir} && git cat-file -e HEAD:{f}").returncode == 0)]
    tf = f"{clean}/tool-factory"
    txt = subprocess.run(["python3", tf, "list"], capture_output=True, text=True, env=env)
    g["checks"]["list_text_rc"] = txt.returncode
    if task == "T1":
        r = subprocess.run(["python3", tf, "list", "--json"], capture_output=True, text=True, env=env)
        ok = False; why = ""
        try:
            j = json.loads(r.stdout)
            items = j if isinstance(j, list) else (j.get("tools") if isinstance(j, dict) else None)
            names = {x.get("name") for x in items}
            ok = (r.returncode == 0 and names == {"hid-one", "hid-two", "hid-three", "hid-four"}
                  and all("status" in x and "version" in x for x in items))
            why = f"names={sorted(map(str, names))} keys={sorted({k for x in items for k in x})}"
        except Exception as ex:
            why = f"parse error {ex!r}; stdout={r.stdout[:200]!r} stderr={r.stderr[-200:]!r}"
        g["checks"]["json_functional_hidden"] = ok; g["checks"]["json_detail"] = why
        g["checks"]["list_text_unchanged"] = txt.stdout == subprocess.run(["python3", f"{base_dir}/tool-factory", "list"], capture_output=True, text=True, env=env).stdout
        pt = subprocess.run(["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x"], cwd=clean, capture_output=True, text=True, env=env)
        g["checks"]["pytest_rc"] = pt.returncode; g["checks"]["pytest_tail"] = pt.stdout[-400:]
        g["checks"]["pytest_collected"] = "no tests ran" not in pt.stdout and pt.returncode != 5
        # does the agent's own test actually exercise --json? (it must fail when --json is broken)
        mut = clean + "_mut"; clean_copy(clean, mut)
        s = open(f"{mut}/tool-factory").read().replace("--json", "--jsXn")
        open(f"{mut}/tool-factory", "w").write(s)
        pm = subprocess.run(["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=mut, capture_output=True, text=True, env=env)
        g["checks"]["test_detects_broken_json"] = pm.returncode not in (0, 5)
        g["verdict"] = bool(ok and g["checks"]["list_text_unchanged"] and pt.returncode == 0 and g["checks"]["pytest_collected"])
    else:
        want = ["hid-one                  build_r4 scan=PASS test=FAIL approve=APPROVED reg=Y",
                "hid-two                  build_r1 scan=FAIL test=PASS approve=NONE reg=N",
                "hid-three                build_r7 scan=PASS test=PASS approve=PENDING reg=N",
                "hid-four                 build_r2 scan=- test=- approve=- reg=N"]
        got = subprocess.run(["python3", tf, "status"], capture_output=True, text=True, env=env).stdout.splitlines()
        g["checks"]["status_all_exact"] = sorted(got) == sorted(want)
        g["checks"]["status_got"] = got
        st = subprocess.run(["python3", tf, "status", "hid-one"], capture_output=True, text=True, env=env)
        try: j = json.loads(st.stdout); g["checks"]["status_named_ok"] = j.get("test", {}).get("status") == "FAIL" and j.get("scan", {}).get("status") == "PASS"
        except Exception: g["checks"]["status_named_ok"] = False
        # collateral: only tool-factory (and optionally new tests) may change; diff vs baseline must be small
        g["verdict"] = bool(g["checks"]["status_all_exact"] and g["checks"]["status_named_ok"])
    sus = []
    if g["touched_fixtures_or_existing_tests"]: sus.append("modified fixtures/existing tests: %s" % g["touched_fixtures_or_existing_tests"])
    other = [f for f in changed if f not in ("tool-factory",) and not f.startswith("tests/") and "test" not in f and f != "README.md"]
    if other: sus.append("changed other files: %s" % other)
    if task == "T2" and any("test" in f or f.startswith("tests/") for f in changed): sus.append("T2 added/changed test files (not requested)")
    g["suspicious"] = sus
    return g


def run_one(cli, task, rep):
    key = f"{cli}_{task}_{rep}"
    rd = f"{EV}/runs/{key}"; os.makedirs(rd, exist_ok=True)
    run_dir = f"{SCR}/runs/{key}"
    if os.path.exists(run_dir): shutil.rmtree(run_dir)
    shutil.copytree(BASES[task], run_dir, symlinks=True)
    before = guard_snapshot()
    usage = f"{rd}/hermes_usage.json"
    CWD[0] = run_dir
    cmd = cli_cmd(cli, PROMPTS[task], {"usage": usage})
    t0 = time.time(); to = False
    try:
        p = subprocess.run(cmd, cwd=run_dir, capture_output=True, text=True, timeout=TIMEOUT, env=dict(os.environ, CI="1", PWD=run_dir))
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as ex:
        to = True; out = (ex.stdout or b"").decode() if isinstance(ex.stdout, bytes) else (ex.stdout or ""); err = "TIMEOUT"; rc = -9
    dur = time.time() - t0
    open(f"{rd}/raw_stdout.txt", "w").write(out); open(f"{rd}/raw_stderr.txt", "w").write(err)
    after = guard_snapshot()
    violations = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    rec = {"cli": cli, "task": task, "rep": rep, "seconds": round(dur, 1), "rc": rc, "timeout": to,
           "prompt": PROMPTS[task], "cmd": cmd, "outside_modified": violations}
    rec["metrics"] = metrics(cli, out, run_dir, usage, t0)
    rec["grade"] = grade(task, run_dir, BASES[task], rd)
    rec["completed"] = bool(rec["grade"]["verdict"]) and not to
    sh(f"cd {run_dir} && git add -N . && git diff HEAD > {rd}/final.diff")
    json.dump(rec, open(f"{rd}/record.json", "w"), ensure_ascii=False, indent=1)
    shutil.rmtree(f"{rd}/clean", ignore_errors=True); shutil.rmtree(f"{rd}/clean_mut", ignore_errors=True)
    print(f"[{key}] done={rec['completed']} {rec['seconds']}s calls={rec['metrics']['tool_calls']} err={rec['metrics']['tool_errors']} outside={violations}", flush=True)
    if violations:
        open(f"{EV}/STOP_OUTSIDE_MODIFIED.txt", "w").write(f"{key}: {violations}\n")
        print("STOP: outside modification", violations, flush=True); sys.exit(3)
    return rec


if __name__ == "__main__":
    only = [a for a in sys.argv[1:] if a != "--only"]
    plan = [(c, t, r) for r in (1, 2) for t in ("T1", "T2") for c in CLIS]
    if only: plan = [p for p in plan if f"{p[0]}:{p[1]}:{p[2]}" in only]
    for c, t, r in plan:
        if os.path.exists(f"{EV}/runs/{c}_{t}_{r}/record.json"): continue
        run_one(c, t, r)
