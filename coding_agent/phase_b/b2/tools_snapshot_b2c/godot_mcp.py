#!/mnt/c/ai_tools/mcp-gateway/venv/bin/python
"""godot-mcp (B2c): Godot 4 tools for local agents, stdio FastMCP, one instance per gateway client. Same architecture as blender_mcp (create group):
 * every Godot call runs in the agent-exec sandbox (no network, /work read-only, only the job dir /work/tool_out/game-<client>-<job>/ writable),
 * the job dir is closed to the sandbox user at rest (ACL, refcounted open while a run is active),
 * the project is COPIED into the job dir (whitelisted roots only, no .git/.godot/symlinks) - results never write back to the work tree,
 * godot_screenshot is asynchronous (detached worker in a systemd --user scope with CPUQuota; ticket file with pid+start time under ~/.local/state/godot-mcp/tickets/<client>/).
Screenshots: NVIDIA is attempted under gpu-lease only when the capability file says it works (renderer=gpu forces the attempt); otherwise a private kwin_wayland --virtual
compositor + Godot (opengl3 -> Mesa llvmpipe) INSIDE the sandbox (no /dev/dri there, so the AMD GPU is invisible); no Xvfb is used (not installed).
usage: godot_mcp.py --client NAME   |   godot_mcp.py --client NAME --worker <ticket.json>"""
import fcntl, hashlib, json, os, re, shutil, subprocess, sys, time, uuid
sys.dont_write_bytecode = True

argv = sys.argv[1:]
CLIENT = argv[argv.index("--client") + 1] if "--client" in argv else "unknown"
if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", CLIENT):
    sys.exit("godot_mcp: bad --client")
WORK = "/mnt/c/ai_projects/agent_work"
TOOL_OUT = os.environ.get("GODOT_MCP_TOOL_OUT", f"{WORK}/tool_out")
GODOT = "/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
SHOT_GD = "/mnt/c/ai_tools/mcp-game/gd/shot.gd"
AUDIT_DIR = "/mnt/c/ai_projects/agent_audit"
GPU_LEASE = os.path.expanduser("~/.local/bin/gpu-lease")
STATE_ROOT = os.path.expanduser("~/.local/state/godot-mcp")
STATE_DIR = f"{STATE_ROOT}/tickets/{CLIENT}"
ACCESS_DIR = f"{STATE_ROOT}/access"
CAP_FILE = f"{STATE_ROOT}/gpu_capability.json"
WORKER_CPUQUOTA = "200%"
ALLOWED_ROOTS = ["/mnt/c/ai_projects/.agent_worktrees", "/mnt/c/ai_projects/.agent_targets"]
MAX_FILE, MAX_TOTAL, MAX_FILES = 50 * 1024 ** 2, 500 * 1024 ** 2, 20000
JOB_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
SCENE_RE = re.compile(r"res://[A-Za-z0-9_./ -]{1,120}\.tscn")
TICKET_RE = re.compile(r"[0-9a-f]{12}")
BENIGN = re.compile(r"Could not create directory|user data dir|app_userdata|user://logs|editor settings|empty path|ALSA|alsa|audio driver|XDG_RUNTIME_DIR|rotate_file|make_dir_recursive|Failed to open log file|zenity|D-Bus|session bus|PipeWire", re.I)


def _audit(rec):
    try:
        os.makedirs(AUDIT_DIR, exist_ok=True)
        with open(f"{AUDIT_DIR}/game_{time.strftime('%Y%m%d')}.jsonl", "a") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "client": CLIENT, **rec}, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------- per-job directory + access control (same scheme as blender_mcp) ----------
def _name(job): return f"game-{CLIENT}-{job}"


def _facl(*a): subprocess.run(["setfacl", *a], check=False, stderr=subprocess.DEVNULL)


def _job(job):
    if not JOB_RE.fullmatch(job or ""): raise ValueError("job must match [a-z0-9][a-z0-9-]{0,31}")
    name = _name(job)
    if not re.fullmatch(r"[a-z][a-z0-9-]{2,40}", name): raise ValueError(f"'{name}' too long (game-<client>-<job> must be <= 41 chars): use a shorter job")
    jd = f"{TOOL_OUT}/{name}"
    if not os.path.isdir(jd):
        os.makedirs(jd, exist_ok=True)
        _facl("-d", "-m", "u:agent:rwx", jd); _facl("-m", "u:agent:---", jd)
    os.makedirs(f"{jd}/logs", exist_ok=True)
    return jd, f"/work/tool_out/{name}", name


def _access(name, delta):
    os.makedirs(ACCESS_DIR, exist_ok=True)
    with open(f"{ACCESS_DIR}/{name}.cnt", "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX); f.seek(0)
        try: n = int(f.read().strip() or 0)
        except ValueError: n = 0
        n = max(0, n + delta); f.seek(0); f.truncate(); f.write(str(n)); f.flush()
        if (delta > 0 and n == 1) or (delta < 0 and n == 0): _facl("-m", "u:agent:rwx" if n else "u:agent:---", f"{TOOL_OUT}/{name}")
        fcntl.flock(f, fcntl.LOCK_UN)


# ---------- project snapshot ----------
def snapshot_project(project, jd):
    """Copy the project into jd/project. Whitelisted roots only, realpath checked, no .git/.godot, no symlinks, size caps."""
    if not isinstance(project, str) or not project: raise ValueError("project must be a path")
    rp = os.path.realpath(project)
    if not any(rp.startswith(r + os.sep) for r in ALLOWED_ROOTS): raise ValueError("project must be inside .agent_worktrees/ or .agent_targets/ (realpath checked)")
    if not os.path.isfile(f"{rp}/project.godot"): raise ValueError("no project.godot at the project root")
    dst = f"{jd}/project"
    shutil.rmtree(dst, ignore_errors=True)
    total = nfiles = 0
    for d, dn, fn in os.walk(rp):
        dn[:] = [x for x in dn if x not in (".git", ".godot") and not os.path.islink(os.path.join(d, x))]
        rel = os.path.relpath(d, rp); os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in fn:
            p = os.path.join(d, f)
            if os.path.islink(p) or not os.path.isfile(p): continue
            sz = os.path.getsize(p); total += sz; nfiles += 1
            if sz > MAX_FILE or total > MAX_TOTAL or nfiles > MAX_FILES: raise ValueError("project too large (50 MB/file, 500 MB, 20000 files)")
            shutil.copyfile(p, os.path.join(dst, rel, f))
    return rp, nfiles


# ---------- sandbox execution ----------
def _agent_cmd(name, inner, timeout, gpu=False):
    c = ["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", name,]
    if gpu: c += ["--gpu", "--env", "GPU_LEASE_ACTIVE=1"]
    return c + ["--timeout", str(timeout), "--"] + inner


def sbx_godot(name, sb, args, timeout=120):
    """-> (rc, stdout+stderr). args use {P} for the project path inside the sandbox."""
    cmd = _agent_cmd(name, ["/usr/bin/env", f"HOME={sb}", "MESA_SHADER_CACHE_DISABLE=true", GODOT] + [a.replace("{P}", f"{sb}/project") for a in args], timeout)   # Godot wants a writable HOME (user-data dir)
    _access(name, +1)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 30, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + "\n" + r.stderr
    except subprocess.TimeoutExpired:
        return -9, "TIMEOUT"
    finally:
        _access(name, -1)


def parse_issues(text):
    """Godot log -> [{kind,message,file,line}] for SCRIPT ERROR / Parse Error / push_error / other ERROR lines (benign noise dropped)."""
    lines = text.splitlines(); out = []; i = 0
    while i < len(lines):
        l = lines[i]
        m = re.match(r"\s*(SCRIPT ERROR|ERROR):\s*(.*)$", l)
        if m and not BENIGN.search(l):
            kind0, msg = m.groups(); at = ""
            for j in range(i + 1, min(i + 4, len(lines))):
                mm = re.match(r"\s*at:\s*(.*)$", lines[j])
                if mm: at = mm.group(1); break
            loc = re.search(r"\((res://[^:)]+):(\d+)\)", at) or re.search(r"(res://[^:\s]+):(\d+)", msg)
            kind = "parse_error" if "Parse Error" in msg else "push_error" if "push_error" in at else "script_error" if kind0 == "SCRIPT ERROR" else "error"
            if not (kind == "error" and msg.startswith("Failed to load script")):
                out.append({"kind": kind, "message": msg.strip()[:240], "file": loc.group(1) if loc else None, "line": int(loc.group(2)) if loc else None, "at": at.strip()[:120]})
        i += 1
    seen, uniq = set(), []
    for x in out:      # Godot prints the same parse error once per load attempt
        k = (x["kind"], x["message"], x["file"], x["line"])
        if k not in seen: seen.add(k); uniq.append(x)
    return uniq


def _log(jd, tool, text):
    p = f"{jd}/logs/{tool}_{time.strftime('%H%M%S')}.log"
    open(p, "w").write(text[-60000:]); return p


# ---------- tickets (same format as blender_mcp) ----------
def _tpath(t): return f"{STATE_DIR}/{t}.json"


def _save(d):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = _tpath(d["ticket"]) + f".tmp{os.getpid()}"
    json.dump(d, open(tmp, "w"), ensure_ascii=False); os.replace(tmp, _tpath(d["ticket"]))


def _starttime(pid):
    try: return int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError): return None


def ticket_alive(d):
    pid = d.get("pid")
    return bool(pid) and _starttime(pid) == d.get("pid_start")


def _refresh(d):
    if d.get("status") in ("queued", "running") and not ticket_alive(d):
        if d.get("pid") is None and time.time() - d.get("created", 0) < 30: return d
        d.update(status="failed", finished=time.time(), error="worker is gone (killed, host restart, or never started)")
        if d.get("holds_access") and d.get("dirname"): _access(d["dirname"], -1); d["holds_access"] = False
        _save(d); _audit({"tool": "godot_screenshot", "job": d.get("job"), "ticket": d["ticket"], "ok": False, "note": "worker gone"})
    return d


def _view(d):
    keep = ("ticket", "status", "job", "created", "started", "finished", "queue_wait_s", "lease", "verdict", "problems", "renderer", "screenshot", "checks", "error", "log", "pid", "attempts")
    out = {k: d[k] for k in keep if k in d}; out["ok"] = d.get("status") == "done" and d.get("verdict") == "PASS"
    if d.get("status") in ("queued", "running"): out["hint"] = "poll godot_log(ticket=...) until status is done or failed"
    return out


def _launch(state_file):
    me = [sys.executable, os.path.realpath(__file__), "--client", CLIENT, "--worker", state_file]
    scope = ["systemd-run", "--user", "--scope", "--quiet", "-p", f"CPUQuota={WORKER_CPUQUOTA}", "--"] + me
    logf = open(state_file + ".worker.log", "ab")
    p = subprocess.Popen(scope, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, start_new_session=True)
    time.sleep(1.5)
    if p.poll() not in (None, 0):
        subprocess.Popen(me, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, start_new_session=True); return "plain"
    return "systemd-scope"


# ---------- screenshot ----------
def _shot_script(name, scene, frames, w, h, out_sb, soft):
    env = ["export HOME=/work/tool_out/%s QT_QPA_PLATFORM=offscreen KWIN_COMPOSE=Q LP_NUM_THREADS=4 MESA_SHADER_CACHE_DISABLE=true" % name, "export XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg.XXXXXX)"]
    if soft: env.append("export LIBGL_ALWAYS_SOFTWARE=1")
    else: env.append("export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json")
    drv = "opengl3"
    return "\n".join(["#!/bin/bash", *env, "unset DISPLAY WAYLAND_DISPLAY", "chmod 700 $XDG_RUNTIME_DIR",
        f"{GODOT} --headless --path /work/tool_out/{name}/project --import >/dev/null 2>&1",
        f"kwin_wayland --virtual --socket gd0 --no-lockscreen --width {w} --height {h} >/work/tool_out/{name}/logs/kwin.log 2>&1 &", "KP=$!; sleep 3",
        f"WAYLAND_DISPLAY=gd0 timeout 90 {GODOT} --display-driver wayland --rendering-driver {drv} --path /work/tool_out/{name}/project --resolution {w}x{h} --audio-driver Dummy --script {SHOT_GD} -- '{scene}' {frames} {out_sb} 2>&1",
        "kill $KP 2>/dev/null; wait 2>/dev/null", ""])


def image_stats(png):
    """Black / monochrome check on a downscaled raw RGB decode (ffmpeg). -> dict"""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", png, "-vf", "scale=160:90:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=60)
    raw = r.stdout
    if r.returncode != 0 or len(raw) < 160 * 90 * 3: return {"readable": False}
    px = [raw[i:i + 3] for i in range(0, 160 * 90 * 3, 3)]
    from collections import Counter
    c = Counter(px); top, n = c.most_common(1)[0]
    mx = max(max(p) for p in px); lum = [(p[0] * 299 + p[1] * 587 + p[2] * 114) // 1000 for p in px]
    mean = sum(lum) / len(lum); std = (sum((x - mean) ** 2 for x in lum) / len(lum)) ** 0.5
    return {"readable": True, "max_channel": mx, "mean_luma": round(mean, 1), "luma_std": round(std, 2), "distinct_colors": len(c), "dominant_fraction": round(n / len(px), 4)}


def _do_shot(d, jd, sb, name):
    w, h = d["w"], d["h"]; out_name = f"shots/shot_{d['ticket']}.png"; os.makedirs(f"{jd}/shots", exist_ok=True)
    attempts = []; used = None; shot_text = ""; rc = None; lease = None
    def run(soft):
        nonlocal shot_text, rc, lease
        script = f"{jd}/run_shot.sh"
        open(script, "w").write(_shot_script(name, d["scene"], d["frames"], w, h, f"{sb}/{out_name}", soft)); os.chmod(script, 0o755)
        inner = [f"{sb}/run_shot.sh"]
        if soft:
            cmd = _agent_cmd(name, inner, 150)
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=200, stdin=subprocess.DEVNULL); rc, shot_text = p.returncode, p.stdout + "\n" + p.stderr
            d.update(status="running", started=d.get("started") or time.time()); _save(d)
        else:
            cmd = [GPU_LEASE, "run", "--class", "BATCH", "--tag", f"game-{CLIENT}-{d['job']}", "--max-wait", "300", "--"] + _agent_cmd(name, inner, 150, True)
            out_p, err_p = f"{jd}/logs/shot_gpu_{d['ticket']}.out", f"{jd}/logs/shot_gpu_{d['ticket']}.err"
            rc, o, e, lease = _leased(d, cmd, out_p, err_p, 300, 180); shot_text = o + "\n" + e
        return shot_text
    def verdict(text, soft):
        probs = []; m = re.search(r"SHOT_RENDERER (.*?) \| (.*?) \| (.*?) \| size=\((\d+), (\d+)\)", text)
        ren = {"adapter": m.group(1), "vendor": m.group(2), "api": m.group(3)} if m else {}
        png = f"{jd}/{out_name}"
        if not os.path.exists(png): probs.append("no screenshot was written")
        if not m: probs.append("godot did not report the renderer")
        iss = [i for i in parse_issues(text) if i["kind"] != "error"]
        if iss: probs.append(f"script errors while running the scene: {iss[0]['message'][:100]}")
        st = image_stats(png) if os.path.exists(png) else {"readable": False}
        if os.path.exists(png) and not st.get("readable"): probs.append("screenshot unreadable")
        elif st.get("readable"):
            if st["max_channel"] <= 10: probs.append("screenshot is black")
            if st["dominant_fraction"] >= 0.9995 or st["distinct_colors"] < 2: probs.append("screenshot is a single colour")
        if not soft and "NVIDIA" not in (ren.get("adapter", "") + ren.get("vendor", "")): probs.append(f"GPU attempt did not use NVIDIA ({ren.get('adapter')})")
        return probs, ren, st
    mode = d["renderer"]; want_gpu = mode == "gpu" or (mode == "auto" and _gpu_capable())
    if want_gpu:
        t = run(False); probs, ren, st = verdict(t, False); attempts.append({"mode": "gpu-lease+nvidia", "ok": not probs, "problems": probs, "adapter": ren.get("adapter")})
        if not probs: used = ("gpu-lease+nvidia", ren, st, probs)
    if not used:
        t = run(True); probs, ren, st = verdict(t, True)
        attempts.append({"mode": "software (private kwin virtual compositor + llvmpipe; no Xvfb)", "ok": not probs, "problems": probs, "adapter": ren.get("adapter")})
        used = ("software-llvmpipe", ren, st, probs)
    mode_s, ren, st, probs = used
    _log(jd, "godot_screenshot", shot_text)
    d.update(status="done" if not probs else "failed", verdict="PASS" if not probs else "FAIL", problems=probs, attempts=attempts, lease=lease, queue_wait_s=(lease or {}).get("wait_s"),
             renderer={"mode": mode_s, **ren}, screenshot=f"{jd}/{out_name}" if os.path.exists(f"{jd}/{out_name}") else None, checks=st, finished=time.time(),
             log=f"{jd}/logs/shot_{d['ticket']}.log", error=None if not probs else "; ".join(probs)[:300])
    open(d["log"], "w").write(shot_text[-60000:])


def _leased(d, cmd, out_p, err_p, max_wait, hard):
    t0 = time.time(); lease = None
    with open(out_p, "w") as fo, open(err_p, "w") as fe:
        proc = subprocess.Popen(cmd, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL)
        while proc.poll() is None:
            if lease is None:
                m = re.search(r"lease #(\d+) granted.*? after ([\d.]+) s", open(err_p, errors="replace").read())
                if m: lease = {"id": int(m.group(1)), "wait_s": float(m.group(2))}; d.update(status="running", lease=lease, queue_wait_s=lease["wait_s"], started=time.time()); _save(d)
            if time.time() - t0 > max_wait + hard: proc.kill(); break
            time.sleep(1)
        rc = proc.wait()
    out, err = open(out_p, errors="replace").read(), open(err_p, errors="replace").read()
    m = re.search(r"lease #(\d+) granted.*? after ([\d.]+) s", err)
    return rc, out, err, ({"id": int(m.group(1)), "wait_s": float(m.group(2))} if m else None)


def _gpu_capable():
    try: return bool(json.load(open(CAP_FILE)).get("gpu_capable"))
    except (OSError, ValueError): return False


def run_worker(state_file):
    d = json.load(open(state_file))
    d.update(pid=os.getpid(), pid_start=_starttime(os.getpid()), status="queued"); _save(d)
    jd, sb, name = _job(d["job"]); _access(name, +1); d.update(holds_access=True, dirname=name); _save(d)
    try: _do_shot(d, jd, sb, name)
    except Exception as e: d.update(status="failed", finished=time.time(), error=f"worker error: {type(e).__name__}: {e}"[:300])
    finally:
        if d.get("holds_access"): _access(name, -1); d["holds_access"] = False
        _save(d); _audit({"tool": "godot_screenshot", "job": d["job"], "ticket": d["ticket"], "ok": d["status"] == "done", "verdict": d.get("verdict"), "lease": d.get("lease"), "renderer": (d.get("renderer") or {}).get("mode")})


if "--worker" in argv:
    run_worker(argv[argv.index("--worker") + 1]); sys.exit(0)

from fastmcp import FastMCP
mcp = FastMCP("godot-game")


@mcp.tool()
def godot_check(project: str, job: str = "main", frames: int = 60, scene: str = "") -> str:
    """Copy a Godot 4 project (from .agent_worktrees/.agent_targets) into the job, import it, run the main scene (or res://x.tscn) for N frames headless. PASS/FAIL + SCRIPT ERROR/Parse Error/push_error with file:line."""
    try:
        jd, sb, name = _job(job); rp, n = snapshot_project(project, jd)
        if scene and not SCENE_RE.fullmatch(scene): raise ValueError("scene must look like res://path/to/scene.tscn")
        frames = max(1, min(int(frames), 600))
    except (ValueError, OSError) as e:
        return json.dumps({"ok": False, "error": str(e)})
    t0 = time.time(); rc1, t1 = sbx_godot(name, sb, ["--headless", "--path", "{P}", "--import"], 180)
    rc2, t2 = sbx_godot(name, sb, ["--headless", "--path", "{P}", "--quit-after", str(frames)] + ([scene] if scene else []), 120)
    issues = parse_issues(t1 + "\n" + t2)
    problems = [f"{i['kind']}: {i['message']}" + (f" ({i['file']}:{i['line']})" if i["file"] else "") for i in issues]
    if rc2 not in (0,): problems.append(f"godot exit code {rc2}")
    missing = sorted(os.path.relpath(os.path.join(dp, f), f"{jd}/project") for dp, dn, fn in os.walk(f"{jd}/project") if ".godot" not in dp for f in fn if f.endswith((".gd", ".gdshader")) and not os.path.exists(os.path.join(dp, f) + ".uid"))
    log = _log(jd, "godot_check", t1 + "\n----\n" + t2)
    gen_uids = {f: open(f"{jd}/project/{f}.uid").read().strip() for f in missing if os.path.exists(f"{jd}/project/{f}.uid")}
    res = {"ok": not problems, "verdict": "PASS" if not problems else "FAIL", "issues": issues, "files_copied": n, "frames": frames, "seconds": round(time.time() - t0, 1), "log": log}
    if gen_uids: res["generated_uids"] = {"note": "new resources had no .uid; Godot generated these - write them next to the files", **gen_uids}
    _audit({"tool": "godot_check", "job": job, "ok": not problems, "seconds": res["seconds"], "n_issues": len(issues)})
    return json.dumps(res, ensure_ascii=False)


@mcp.tool()
def godot_test(project: str, job: str = "main") -> str:
    """Copy the project into the job, import, run res://tests/run_tests.gd headless (exit 1 on failure). Returns PASS/FAIL per test."""
    try:
        jd, sb, name = _job(job); rp, n = snapshot_project(project, jd)
    except (ValueError, OSError) as e:
        return json.dumps({"ok": False, "error": str(e)})
    if not os.path.exists(f"{jd}/project/tests/run_tests.gd"):
        return json.dumps({"ok": False, "verdict": "FAIL", "error": "tests/run_tests.gd not found in the project"})
    t0 = time.time(); rc1, t1 = sbx_godot(name, sb, ["--headless", "--path", "{P}", "--import"], 180)
    rc, t2 = sbx_godot(name, sb, ["--headless", "--path", "{P}", "--script", "res://tests/run_tests.gd"], 120)
    tests = [{"name": m.group(2).strip(), "result": m.group(1)} for m in re.finditer(r"^(PASS|FAIL) (.+)$", t2, re.M)]
    issues = parse_issues(t1 + "\n" + t2)
    failed = [t for t in tests if t["result"] == "FAIL"]
    ok = rc == 0 and tests and not failed and not issues
    log = _log(jd, "godot_test", t1 + "\n----\n" + t2)
    res = {"ok": bool(ok), "verdict": "PASS" if ok else "FAIL", "exit_code": rc, "passed": len(tests) - len(failed), "failed": len(failed), "tests": tests, "issues": issues, "seconds": round(time.time() - t0, 1), "log": log}
    if not tests: res["error"] = "no 'PASS name' / 'FAIL name' lines in the output (does run_tests.gd print them?)"
    _audit({"tool": "godot_test", "job": job, "ok": bool(ok), "passed": res["passed"], "failed": res["failed"]})
    return json.dumps(res, ensure_ascii=False)


@mcp.tool()
def godot_screenshot(project: str, scene: str = "", frames: int = 30, resolution: str = "1280x720", job: str = "main", renderer: str = "auto", wait: int = 55) -> str:
    """Async screenshot of a scene (default main scene) after N frames, max 1280x720. Reports the renderer honestly (software llvmpipe unless NVIDIA works under gpu-lease) and checks not black / not single-colour. Poll godot_log(ticket)."""
    try:
        jd, sb, name = _job(job); rp, n = snapshot_project(project, jd)
        m = re.fullmatch(r"(\d{2,4})x(\d{2,4})", resolution or "")
        if not m: raise ValueError("resolution must be WxH")
        w, h = min(int(m.group(1)), 1280), min(int(m.group(2)), 720)
        if scene and not SCENE_RE.fullmatch(scene): raise ValueError("scene must look like res://path/to/scene.tscn")
        if renderer not in ("auto", "software", "gpu"): raise ValueError("renderer must be auto|software|gpu")
        frames = max(2, min(int(frames), 600))
    except (ValueError, OSError) as e:
        return json.dumps({"ok": False, "error": str(e)})
    t = uuid.uuid4().hex[:12]
    d = {"ticket": t, "client": CLIENT, "job": job, "dirname": name, "kind": "shot", "status": "queued", "created": time.time(), "pid": None, "scene": scene, "frames": frames, "w": w, "h": h, "renderer": renderer}
    _save(d); how = _launch(_tpath(t)); _audit({"tool": "godot_screenshot", "job": job, "ticket": t, "ok": None, "note": f"queued ({how})"})
    end = time.time() + max(0, min(60, int(wait)))
    while time.time() < end:
        time.sleep(1); d = _refresh(json.load(open(_tpath(t))))
        if d["status"] in ("done", "failed"): break
    return json.dumps(_view(d), ensure_ascii=False)


@mcp.tool()
def godot_log(job: str = "main", ticket: str = "", tail: int = 40) -> str:
    """With ticket: screenshot status (queued|running|done|failed). Without: tail of the latest godot_* log of the job."""
    if ticket:
        if not TICKET_RE.fullmatch(ticket): return json.dumps({"ok": False, "error": "bad ticket id"})
        try: d = _refresh(json.load(open(_tpath(ticket))))
        except (OSError, ValueError): return json.dumps({"ok": False, "error": "unknown ticket (tickets are per client)"})
        return json.dumps(_view(d), ensure_ascii=False)
    try: jd, sb, name = _job(job)
    except ValueError as e: return json.dumps({"ok": False, "error": str(e)})
    logs = sorted((f for f in os.listdir(f"{jd}/logs") if f.startswith("godot_")), key=lambda f: os.path.getmtime(f"{jd}/logs/{f}"))
    if not logs: return json.dumps({"ok": False, "error": "no godot_* logs in this job yet"})
    txt = open(f"{jd}/logs/{logs[-1]}", errors="replace").read().splitlines()[-max(1, min(int(tail), 200)):]
    return json.dumps({"ok": True, "log": f"{jd}/logs/{logs[-1]}", "tail": txt}, ensure_ascii=False)


if __name__ == "__main__":
    os.makedirs(STATE_DIR, exist_ok=True)
    mcp.run()
