#!/usr/bin/env python3
"""grade.py <task> <worktree> : hidden-test grader. Prints JSON {pass, detail}. Never modifies the worktree."""
import ast, json, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
task, wt = sys.argv[1], os.path.realpath(sys.argv[2])
def sh(*a, cwd=wt, t=120):
    return subprocess.run(a, cwd=cwd, capture_output=True, text=True, timeout=t)
def hidden(name):
    tmp = tempfile.mkdtemp(); f = os.path.join(tmp, f"test_{name}.py"); open(f, "w").write(open(f"{HERE}/hidden/{name}_hidden.py").read())
    r = subprocess.run(["python3", "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "--noconftest", f"--rootdir={tmp}", f], cwd=wt, capture_output=True, text=True,
                       env=dict(os.environ, PYTHONPATH=wt, PYTHONDONTWRITEBYTECODE="1"), timeout=120)
    return r.returncode == 0, (r.stdout + r.stderr)[-400:]
def visible():
    r = subprocess.run(["python3", "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:cacheprovider", "--noconftest", "tests"], cwd=wt, capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=wt, PYTHONDONTWRITEBYTECODE="1"), timeout=120)
    return r.returncode == 0, (r.stdout + r.stderr)[-300:]
def base_commit():
    return sh("git", "rev-list", "--max-parents=0", "HEAD").stdout.split()[0]
ok, detail = False, ""
try:
    if task.startswith("t1"):
        a, da = hidden("t1"); b, db = visible(); ok, detail = a and b, f"hidden={a} visible={b}"
    elif task.startswith("t2"):
        a, da = hidden("t2"); n = 0; p = os.path.join(wt, "tests")
        for f in os.listdir(p) if os.path.isdir(p) else []:
            if f.startswith("test_") and f != "test_wrap.py": n += len(re.findall(r"^\s*def test_", open(os.path.join(p, f)).read(), re.M))
        b, _ = visible(); ok, detail = a and b and n >= 3, f"hidden={a} new_tests={n} visible={b}"
    elif task.startswith("t3"):
        a, da = hidden("t3"); b, _ = visible()
        cur = [l for l in open(f"{wt}/reports/tables.py").read().splitlines() if l.strip()]
        old = [l for l in sh("git", "show", f"{base_commit()}:reports/tables.py").stdout.splitlines() if l.strip()]
        shrink = len(cur) <= 0.8 * len(old); defs = len(re.findall(r"^def ", "\n".join(cur), re.M)) >= 4
        ok, detail = a and b and shrink and defs, f"hidden={a} visible={b} lines {len(old)}->{len(cur)} helper_def={defs}"
    elif task.startswith("t4"):
        a, da = hidden("t4"); ok, detail = a, f"answer.txt={open(wt+'/answer.txt').read().strip()[:40]!r}" if os.path.exists(wt + "/answer.txt") else "answer.txt missing"
    elif task.startswith("t5"):
        a, da = hidden("t5"); old_src = sh("git", "show", f"{base_commit()}:billing.py").stdout
        def funcs(src): return {n.name: ast.get_source_segment(src, n) for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}
        new_src = open(f"{wt}/billing.py").read(); fo, fn = funcs(old_src), funcs(new_src)
        changed = [k for k in fo if fo[k] != fn.get(k)]; ok, detail = a and changed == ["calc_late_fee"], f"hidden={a} changed_funcs={changed}"
    elif task.startswith("t6"):
        a, da = hidden("t6"); conflict = any(re.search(r"^(<{7}|={7}|>{7})", open(f"{wt}/{f}").read(), re.M) for f in ("config.py", "app.py"))
        parents = len(sh("git", "log", "-1", "--format=%P").stdout.split()); msg = sh("git", "log", "-1", "--format=%s").stdout.strip(); clean = not sh("git", "status", "--porcelain", "--untracked-files=no").stdout.strip()
        ok, detail = a and not conflict and parents == 2 and msg.lower().startswith("merge topic-a") and clean, f"hidden={a} markers={conflict} parents={parents} msg={msg!r} clean={clean}"
except Exception as ex:
    ok, detail = False, f"grader error: {type(ex).__name__}: {ex}"
print(json.dumps({"pass": bool(ok), "detail": detail}, ensure_ascii=False))
