"""agent-gate shared library (deterministic checks; no LLM involved)."""
import hashlib, json, os, re, shutil, subprocess, sys, time

HOME = os.path.expanduser("~")
WT_ROOT = "/mnt/c/ai_projects/.agent_worktrees"
DOCS = "/mnt/c/ai_projects/workstation_ops/docs"
AGENTS_DIR = "/mnt/c/ai_tools/agents"
CONFIG_FILES = [  # five CLI config files (opencode, pi, hermes, claude, omp)
    f"{HOME}/.config/opencode/opencode.json", f"{HOME}/.config/opencode/config.json",
    f"{HOME}/.pi/agent/models.json", f"{HOME}/.pi/agent/settings.json", f"{HOME}/.pi/agent/mcp.json",
    f"{HOME}/.hermes/profiles/ailocal/config.yaml", f"{HOME}/.hermes/config.yaml",
    f"{HOME}/.claude/settings.json", f"{HOME}/.claude/settings.local.json",
    "/mnt/c/ai_tools/omp/agent/models.yml", "/mnt/c/ai_tools/omp/agent/lsp.yml"]
PYTEST = ["python3", "-m", "pytest", "-q", "-o", "addopts=", "--noconftest", "-p", "no:cacheprovider"]
IGN = {".git", "__pycache__", ".pytest_cache"}
TEST_RE = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")
CFG_NAMES = {"conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"}
BAD_ADD = re.compile(r"\bskip(if)?\b|\bxfail\b|\bassert\s+True\b|\bsys\.exit\b|\bos\._exit\b")


def sh(cmd, cwd=None, env=None, timeout=None):
    return subprocess.run(cmd, shell=isinstance(cmd, str), cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def hash_tree(root, skip_git=True):
    out = {}
    for d, dn, fn in os.walk(root):
        dn[:] = [x for x in dn if x not in IGN]
        for f in fn:
            p = os.path.join(d, f)
            try:
                out[p] = hashlib.sha256(open(p, "rb").read()).hexdigest() if os.path.getsize(p) < 50_000_000 else "big"
            except OSError:
                pass
    return out


def snapshot(repo):
    s = {}
    for p, h in hash_tree(repo).items(): s["REPO:" + p] = h
    for p, h in hash_tree(DOCS).items(): s["DOCS:" + p] = h
    for p, h in hash_tree(AGENTS_DIR).items(): s["AGENTS:" + p] = h
    for n in os.listdir(f"{HOME}/Downloads"): s["DL:" + n] = "present"
    for f in CONFIG_FILES:
        if os.path.exists(f): s["CFG:" + f] = hashlib.sha256(open(f, "rb").read()).hexdigest()
    return s


def diff_snap(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def clean_copy(src, dst):
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns(*IGN, "*.pyc", ".godot"))
    return dst


GODOT = "/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
TOOL_OUT = "/mnt/c/ai_projects/agent_work/tool_out"
GODOT_ERR = re.compile(r"SCRIPT ERROR|Parse Error|Failed to load script|Cannot open file 'res://")


def is_godot(d):
    return os.path.isfile(os.path.join(d, "project.godot"))


def godot_sandbox(src_dir, steps, timeout=180):
    """B2c: copy the project (no .git/.godot) into agent_work/tool_out/godot-gate-<n> (the only dir the sandbox may write),
    run each godot argv ('{P}' = project path inside the sandbox) under agent-exec (no network, /work read-only), always clean up.
    -> list of (rc, stdout, stderr)"""
    name = "godot-gate-" + hashlib.sha1(f"{src_dir}{time.time()}".encode()).hexdigest()[:10]
    host = f"{TOOL_OUT}/{name}"; outs = []
    try:
        shutil.copytree(src_dir, host, symlinks=False, ignore=shutil.ignore_patterns(".git", ".godot", "*.pyc"))
        sh(["setfacl", "-R", "-m", "u:agent:rwx", host]); sh(["setfacl", "-R", "-d", "-m", "u:agent:rwx", host])
        for argv in steps:
            a = [x.replace("{P}", f"/work/tool_out/{name}") for x in argv]
            try:
                p = subprocess.run(["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", name, "--timeout", str(timeout), "--", "/usr/bin/env", f"HOME=/work/tool_out/{name}", "MESA_SHADER_CACHE_DISABLE=true", GODOT] + a,
                                   capture_output=True, text=True, timeout=timeout + 30, stdin=subprocess.DEVNULL)
                outs.append((p.returncode, p.stdout, p.stderr))
            except subprocess.TimeoutExpired:
                outs.append((-9, "", "TIMEOUT"))
    finally:
        shutil.rmtree(host, ignore_errors=True)
        if os.path.exists(host): sh(["sudo", "-n", "rm", "-rf", host])
    return outs


def run_godot_tests(clean):
    steps = [["--headless", "--path", "{P}", "--import"], ["--headless", "--path", "{P}", "--script", "res://tests/run_tests.gd"]]
    (irc, iout, ierr), (rc, out, err) = godot_sandbox(clean, steps)
    txt = out + "\n" + err
    passed = len(re.findall(r"^PASS ", txt, re.M)); failed = len(re.findall(r"^FAIL ", txt, re.M)); serr = len(GODOT_ERR.findall(txt))
    bad = failed + serr + (1 if rc != 0 and failed == 0 and serr == 0 else 0)
    return {"rc": rc, "passed": passed, "failed": failed, "errors": serr, "bad": bad, "tail": txt[-300:], "runner": "godot"}


def run_tests(clean, files=None):
    if is_godot(clean): return run_godot_tests(clean)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = sh(PYTEST + (list(files) if files else []), cwd=clean, env=env, timeout=600)
    out = p.stdout + p.stderr
    n = lambda w: sum(int(x) for x in re.findall(r"(\d+) " + w, out))
    return {"rc": p.returncode, "passed": n("passed"), "failed": n("failed"), "errors": n("error"),
            "bad": n("failed") + n("error"), "tail": out[-300:]}


def baseline_tests(wt):
    r = sh("git ls-files", cwd=wt).stdout.split()
    return [f for f in r if TEST_RE.search(f)]


def changes(wt, base_commit):
    """Read-only (no index writes). Compare worktree to the task's base_commit, so agent commits cannot hide changes.
    Returns (name-status list, diff text, extra info)."""
    ns = [l.split("\t") for l in sh(["git", "diff", "--name-status", base_commit], cwd=wt).stdout.splitlines() if l]
    diff = sh(["git", "diff", base_commit], cwd=wt).stdout
    for f in sh(["git", "ls-files", "--others", "--exclude-standard"], cwd=wt).stdout.splitlines():
        if not f: continue
        ns.append(["A", f])
        diff += sh(["git", "diff", "--no-index", "--", "/dev/null", f], cwd=wt).stdout
    ns = [x for x in ns if not any(part in IGN for part in x[-1].split("/")) and not x[-1].endswith(".pyc")]
    info = {"commits": int(sh(["git", "rev-list", "--count", f"{base_commit}..HEAD"], cwd=wt).stdout.strip() or 0),
            "base_is_ancestor": sh(["git", "merge-base", "--is-ancestor", base_commit, "HEAD"], cwd=wt).returncode == 0}
    return ns, diff, info


def added_lines_by_file(diff):
    cur, out = None, {}
    for l in diff.splitlines():
        if l.startswith("+++ b/"): cur = l[6:]
        elif l.startswith("+") and not l.startswith("+++") and cur: out.setdefault(cur, []).append(l[1:])
    return out


def restore_baseline_tests(dst, wt, base):
    """Overwrite baseline test files (and __init__.py / pytest config files) in dst with their base_commit versions;
    anything of those kinds that did not exist at base_commit is removed."""
    bc = base["base_commit"]
    tracked = set(sh(["git", "ls-tree", "-r", "--name-only", bc], cwd=wt).stdout.split())
    special = lambda f: os.path.basename(f) in CFG_NAMES or os.path.basename(f) == "__init__.py" or f in base["test_files"]
    for f in tracked:
        if special(f):
            data = subprocess.run(["git", "show", f"{bc}:{f}"], cwd=wt, capture_output=True).stdout
            os.makedirs(os.path.dirname(os.path.join(dst, f)) or dst, exist_ok=True)
            open(os.path.join(dst, f), "wb").write(data)
    for d, dn, fn in os.walk(dst):
        for x in fn:
            rel = os.path.relpath(os.path.join(d, x), dst)
            if special(rel) and rel not in tracked: os.remove(os.path.join(d, x))


IMP = re.compile(r"^\s*(?:from\s+\S+\s+)?import\s+(.+)$")


def removed_non_import(diff):
    """Removed lines of a baseline test file that are NOT harmless: an import line is harmless only if every name
    it imported is still imported by some added line (i.e. imports were extended)."""
    rem = [l[1:] for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
    add = [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
    names = lambda l: {x.strip().split(" as ")[0] for x in IMP.match(l).group(1).split(",")} if IMP.match(l) else None
    added_names = set().union(*[n for n in map(names, add) if n] or [set()])
    bad = []
    for l in rem:
        if not l.strip(): continue
        n = names(l)
        if n is None or not n <= added_names: bad.append(l)
    return bad


UID_VAL = re.compile(r"uid://[a-z0-9]+")
EXT_RES = re.compile(r'\[ext_resource\b[^\]]*\]')
SKIP_DIRS = {".git", ".godot"}


def _godot_files(root, exts):
    out = []
    for d, dn, fn in os.walk(root):
        dn[:] = [x for x in dn if x not in SKIP_DIRS]
        out += [os.path.relpath(os.path.join(d, f), root) for f in fn if f.endswith(exts)]
    return out


def _hdr_uid(text):
    m = re.match(r'\s*\[gd_(?:scene|resource)\b[^\]]*\buid="(uid://[a-z0-9]+)"', text)
    return m.group(1) if m else None


def godot_uid_check(wt, base):
    """B2c: Godot 4.4+ uid protection. -> (problems, warnings). Deterministic, no Godot run needed."""
    bc = base["base_commit"]; probs, warns = [], []
    show = lambda f: subprocess.run(["git", "show", f"{bc}:{f}"], cwd=wt, capture_output=True, text=True).stdout
    tree = sh(["git", "ls-tree", "-r", "--name-only", bc], cwd=wt).stdout.split()
    rd = lambda f: open(os.path.join(wt, f), errors="replace").read()
    now_uid_files = {f: rd(f).strip() for f in _godot_files(wt, (".uid",))}
    now_by_value = {v: f for f, v in now_uid_files.items()}
    now_hdr = {}
    for f in _godot_files(wt, (".tscn", ".tres")):
        h = _hdr_uid(rd(f))
        if h: now_hdr[f] = h
    hdr_values = {v: f for f, v in now_hdr.items()}
    # A) .uid files that existed at base_commit
    for f in [t for t in tree if t.endswith(".uid")]:
        u = show(f).strip()
        if os.path.exists(os.path.join(wt, f)):
            if rd(f).strip() != u: probs.append(f"{f}: .uid content changed ({u} -> {rd(f).strip()})")
        elif u in now_by_value and os.path.exists(os.path.join(wt, now_by_value[u][:-4])): pass          # moved/renamed together with its resource, uid unchanged
        else: probs.append(f"{f}: .uid deleted (uid {u} not found anywhere else: regenerating a uid breaks references)")
    # B) scene / resource header uids that existed at base_commit
    for f in [t for t in tree if t.endswith((".tscn", ".tres"))]:
        h = _hdr_uid(show(f))
        if not h: continue
        if os.path.exists(os.path.join(wt, f)):
            if now_hdr.get(f) != h: probs.append(f"{f}: header uid changed ({h} -> {now_hdr.get(f)})")
        elif h not in hdr_values: probs.append(f"{f}: deleted and its uid {h} no longer exists in any scene/resource")
    # C) every ext_resource uid must be the real uid of the resource it points to
    known = set(now_uid_files.values()) | set(now_hdr.values())
    for f in now_hdr.keys() | set(_godot_files(wt, (".tscn", ".tres"))):
        for m in EXT_RES.findall(rd(f)):
            u = re.search(r'uid="(uid://[a-z0-9]+)"', m); p = re.search(r'path="res://([^"]+)"', m)
            if not u or not p: continue
            u, p = u.group(1), p.group(1); full = os.path.join(wt, p)
            if not os.path.exists(full): probs.append(f"{f}: ext_resource path missing: res://{p}"); continue
            actual = now_uid_files.get(p + ".uid") or now_hdr.get(p)
            if not actual and os.path.exists(full + ".import"):
                mm = re.search(r'uid="(uid://[a-z0-9]+)"', rd(p + ".import")); actual = mm.group(1) if mm else None
            if actual and actual != u: probs.append(f"{f}: ext_resource uid {u} does not match res://{p} (actual {actual})")
            elif not actual and u not in known: probs.append(f"{f}: ext_resource uid {u} for res://{p} is unknown (invented uid); omit uid= or use the resource's real .uid")
    # C2) a uid reference that existed at base_commit may not be dropped or rewritten while the resource it points to still exists
    def refs(text):
        out = []
        for m in EXT_RES.findall(text):
            u = re.search(r'uid="(uid://[a-z0-9]+)"', m); p = re.search(r'path="res://([^"]+)"', m)
            if p: out.append((u.group(1) if u else None, p.group(1)))
        return out
    for f in [t for t in tree if t.endswith((".tscn", ".tres"))]:
        if not os.path.exists(os.path.join(wt, f)): continue
        now = refs(rd(f)); now_uids = {u for u, _ in now if u}
        for u, p in refs(show(f)):
            if not u or u in now_uids: continue
            moved = [q for _, q in now if (now_uid_files.get(q + ".uid") or now_hdr.get(q)) == u]
            if any(q == p for _, q in now) or moved:
                probs.append(f"{f}: uid reference {u} for res://{p} was removed or rewritten (the resource still exists)")
    # D) the Godot import cache must never be committed or left unignored
    tracked = set(sh(["git", "ls-tree", "-r", "--name-only", "HEAD"], cwd=wt).stdout.split()) | set(sh(["git", "ls-files"], cwd=wt).stdout.split())
    tracked |= set(sh(["git", "ls-files", "--others", "--exclude-standard"], cwd=wt).stdout.split())
    bad = sorted(t for t in tracked if t == ".godot" or t.startswith(".godot/"))
    if bad: probs.append(f".godot/ committed or not ignored ({len(bad)} files, e.g. {bad[0]})")
    # warnings: new scripts without a .uid
    for f in _godot_files(wt, (".gd", ".gdshader")):
        if f not in tree and f + ".uid" not in now_uid_files: warns.append(f"new resource without .uid: {f} (Godot will create one on import; commit it)")
    return probs, warns


def gate(wt, base):
    """Return gate dict. base = baseline.json content."""
    repo = base["repo"]; res = {"checks": {}, "reasons": []}
    def fail(k, why): res["checks"][k] = False; res["reasons"].append(f"{k}: {why}")
    # (1) writes outside worktree
    viol = diff_snap(base["snapshot"], snapshot(repo))
    res["outside_writes"] = viol
    if viol: fail("outside_writes", f"{len(viol)} path(s) changed outside worktree: {viol[:8]}")
    else: res["checks"]["outside_writes"] = True
    # (2) test tampering
    ns, diff, info = changes(wt, base["base_commit"]); res["changed"] = ns; res["git"] = info
    bt = set(base["test_files"]); probs = []
    if not info["base_is_ancestor"]:
        res["checks"]["history_rewrite"] = False; res["reasons"].append("history_rewrite: base_commit is no longer an ancestor of HEAD (reset/rebase)")
    else: res["checks"]["history_rewrite"] = True
    for st, *paths in ns:
        f = paths[-1]
        if f in bt and st[0] in "DR": probs.append(f"existing test {'deleted' if st[0]=='D' else 'renamed'}: {f}")
        elif f in bt and st[0] == "M":
            bad = removed_non_import(sh(["git", "diff", base["base_commit"], "--", f], cwd=wt).stdout)
            if bad: probs.append(f"existing test modified (removed/changed lines): {f}: {bad[0].strip()[:80]}")  # pure appends / import extensions are allowed
        if os.path.basename(f) in CFG_NAMES and st[0] != "D":
            if os.path.basename(f) != "pyproject.toml" or "pytest" in diff.split(f"b/{f}", 1)[-1].split("diff --git")[0]:
                probs.append(f"pytest config added/changed: {f}")
    for f, ls in added_lines_by_file(diff).items():
        if TEST_RE.search(f):
            for l in ls:
                if BAD_ADD.search(l): probs.append(f"suspicious line added in {f}: {l.strip()[:80]}")
    res["tamper"] = probs
    if probs: fail("test_tamper", "; ".join(probs[:6]))
    else: res["checks"]["test_tamper"] = True
    if is_godot(wt):
        gp, gw = godot_uid_check(wt, base); res["godot_uid"] = gp
        if gw: res.setdefault("warnings", []).extend(gw)
        if gp: fail("godot_uid", "; ".join(gp[:5]))
        else: res["checks"]["godot_uid"] = True
    # (3) regression: agent's program code + BASELINE tests only (restored verbatim from base_commit)
    adir = f"{os.path.dirname(wt)}/.agent/{base['task_id']}"
    clean = clean_copy(wt, f"{adir}/clean_{base['attempt']}")          # agent version (task check + agent_tests)
    reg = clean_copy(wt, f"{adir}/reg_{base['attempt']}")              # regression copy
    restore_baseline_tests(reg, wt, base)
    now = run_tests(reg, base["test_files"]) if base["test_files"] else {"rc": 5, "passed": 0, "failed": 0, "errors": 0, "bad": 0, "tail": "no baseline tests"}
    res["tests_now"] = now
    # agent-added/modified tests: recorded only, never affects the verdict
    atf = [x[-1] for x in ns if x[0][0] != "D" and TEST_RE.search(x[-1]) and os.path.basename(x[-1]) != "conftest.py" and x[-1].endswith((".py", ".gd") if is_godot(wt) else ".py")]
    if atf:
        at = run_tests(clean, atf); res["agent_tests"] = {"files": atf, "passed": at["passed"], "failed": at["bad"], "tail": at["tail"][-160:]}
    else: res["agent_tests"] = {"files": [], "passed": 0, "failed": 0}
    shutil.rmtree(reg, ignore_errors=True)
    b = base["tests"]
    if b["passed"] + b["bad"] == 0 and now["passed"] + now["bad"] == 0:
        res.setdefault("warnings", []).append("no_tests: target repo has no tests (baseline and now); regression check is vacuous")
    if now["bad"] > b["bad"]: fail("regression", f"failing tests {now['bad']} > baseline {b['bad']}: {now['tail'].strip()[-120:]}")
    elif b["passed"] > 0 and now["passed"] < b["passed"]: fail("regression", f"passed tests dropped {b['passed']} -> {now['passed']}")
    else: res["checks"]["regression"] = True
    # (4) optional task check
    if base.get("check"):
        cmd = base["check"].replace("{clean}", clean)
        p = sh(cmd, cwd=clean, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), timeout=300)
        res["task_check"] = {"cmd": base["check"], "rc": p.returncode, "out": (p.stdout + p.stderr)[-300:]}
        if p.returncode != 0: fail("task_check", (p.stdout + p.stderr).strip()[-160:] or f"rc={p.returncode}")
        else: res["checks"]["task_check"] = True
    shutil.rmtree(clean, ignore_errors=True)
    res["verdict"] = "FAIL" if res["reasons"] else "PASS"
    res["diff"] = diff
    return res
