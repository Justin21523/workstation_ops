#!/mnt/c/ai_tools/mcp-gateway/venv/bin/python
"""blender-mcp (B2a + fix): slim Blender tools for local agents, stdio FastMCP, one instance per gateway client.
Every Blender call is `blender -b --factory-startup --disable-autoexec --threads 4 <abs.blend> -P <script>` inside the agent-exec sandbox
(no network, /work read-only, only the JOB's own dir /work/tool_out/create-<client>-<job>/ writable).
Per-job isolation: the job dir is only accessible to the sandbox user (agent) while a run on that job is active (ACL grant/revoke, refcounted).
render_views is asynchronous: a detached worker (systemd-run --user --scope --CPUQuota, outside the gateway's cgroup) takes a gpu-lease BATCH
lease, renders, verifies, and updates a ticket file under ~/.local/state/blender-mcp/tickets/<client>/ (not visible inside the sandbox).
usage: blender_mcp.py --client NAME   |   blender_mcp.py --client NAME --worker <ticket.json>"""
import fcntl, json, os, re, shutil, subprocess, sys, time, uuid
sys.dont_write_bytecode = True

argv = sys.argv[1:]
CLIENT = argv[argv.index("--client") + 1] if "--client" in argv else "unknown"
if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", CLIENT):
    sys.exit("blender_mcp: bad --client")
WORK = "/mnt/c/ai_projects/agent_work"
TOOL_OUT = os.environ.get("BLENDER_MCP_TOOL_OUT", f"{WORK}/tool_out")
BLENDER = "/mnt/c/ai_tools/blender/current/blender"
SCRIPTS = "/mnt/c/ai_tools/mcp-create/bpy_scripts"
AUDIT_DIR = "/mnt/c/ai_projects/agent_audit"
GPU_LEASE = os.path.expanduser("~/.local/bin/gpu-lease")
STATE_ROOT = os.path.expanduser("~/.local/state/blender-mcp")
STATE_DIR = f"{STATE_ROOT}/tickets/{CLIENT}"
ACCESS_DIR = f"{STATE_ROOT}/access"
THREADS = "4"          # blender --threads (CPU cap per Blender process); the sandbox slice agent.slice adds CPUQuota=1600%
WORKER_CPUQUOTA = "200%"
SOFT_GPU = re.compile(r"llvmpipe|mesa|radeon|\bamd\b|r9700|softpipe|swrast", re.I)
JOB_RE, BLEND_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}"), re.compile(r"[A-Za-z0-9_.-]{1,60}\.blend")
TICKET_RE = re.compile(r"[0-9a-f]{12}")


def _audit(rec):
    try:
        os.makedirs(AUDIT_DIR, exist_ok=True)
        with open(f"{AUDIT_DIR}/create_{time.strftime('%Y%m%d')}.jsonl", "a") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "client": CLIENT, **rec}, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------- per-job directory + access control ----------
def _name(job): return f"create-{CLIENT}-{job}"


def _facl(*a):
    subprocess.run(["setfacl", *a], check=False, stderr=subprocess.DEVNULL)


def _job(job, blend="scene.blend"):
    if not JOB_RE.fullmatch(job or ""): raise ValueError("job must match [a-z0-9][a-z0-9-]{0,31}")
    if not BLEND_RE.fullmatch(blend or ""): raise ValueError("blend must be a plain file name ending in .blend")
    name = _name(job)
    if not re.fullmatch(r"[a-z][a-z0-9-]{2,40}", name): raise ValueError(f"'{name}' too long (create-<client>-<job> must be <= 41 chars): use a shorter job")
    jd = f"{TOOL_OUT}/{name}"
    if not os.path.isdir(jd):
        os.makedirs(jd, exist_ok=True)
        _facl("-d", "-m", "u:agent:rwx", jd)        # children inherit agent access; the job dir itself is closed at rest
        _facl("-m", "u:agent:---", jd)
    os.makedirs(f"{jd}/logs", exist_ok=True)
    return jd, f"/work/tool_out/{name}", f"/work/tool_out/{name}/{blend}", name


def _access(name, delta):
    """Refcounted ACL toggle on the job dir: agent may enter it only while >=1 run is active."""
    os.makedirs(ACCESS_DIR, exist_ok=True)
    with open(f"{ACCESS_DIR}/{name}.cnt", "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX); f.seek(0)
        try: n = int(f.read().strip() or 0)
        except ValueError: n = 0
        n = max(0, n + delta)
        f.seek(0); f.truncate(); f.write(str(n)); f.flush()
        if (delta > 0 and n == 1) or (delta < 0 and n == 0):
            _facl("-m", "u:agent:rwx" if n else "u:agent:---", f"{TOOL_OUT}/{name}")
        fcntl.flock(f, fcntl.LOCK_UN)


def _cmd(tool, job, script, params, blend, gpu, timeout, max_wait, open_blend):
    jd, sb, sb_blend, name = _job(job, blend)
    pf = f".params_{tool}.json"
    json.dump({**params, "blend": sb_blend, "job_dir": sb}, open(f"{jd}/{pf}", "w"))
    inner = [BLENDER, "-b", "--factory-startup", "--disable-autoexec", "--threads", THREADS] + ([sb_blend] if open_blend else []) + \
            ["-P", f"{SCRIPTS}/{script}", "--", f"{sb}/{pf}"]
    cmd = ["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", name]
    if gpu: cmd += ["--gpu", "--env", "GPU_LEASE_ACTIVE=1"]
    cmd += ["--timeout", str(timeout), "--"] + inner
    if gpu: cmd = [GPU_LEASE, "run", "--class", "BATCH", "--tag", f"create-{CLIENT}-{job}", "--max-wait", str(max_wait), "--"] + cmd
    return cmd, jd, sb, name


def _tags(out):
    tags = {}
    for line in out.splitlines():
        m = re.match(r"([A-Z_]+) (\{.*\})$", line)
        if m:
            try: tags[m.group(1)] = json.loads(m.group(2))
            except ValueError: pass
    return tags


def _run(tool, job, script, params, blend="scene.blend", timeout=120, need_blend=True, open_blend=True):
    """Synchronous, non-GPU Blender call in the sandbox."""
    jd, sb, sb_blend, name = _job(job, blend)
    if need_blend and not os.path.exists(f"{jd}/{blend}"):
        return {"ok": False, "error": f"{blend} not found in job '{job}' (create it with run_bpy first)"}
    cmd, jd, sb, name = _cmd(tool, job, script, params, blend, False, timeout, 0, open_blend)
    t0 = time.time(); _access(name, +1)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 30, stdin=subprocess.DEVNULL)
        out, err, rc = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, err, rc = (e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")), "TIMEOUT", -9
    finally:
        _access(name, -1)
    log = f"{jd}/logs/{tool}_{time.strftime('%H%M%S')}.log"
    open(log, "w").write(f"$ {' '.join(cmd)}\n--- stdout ---\n{out}\n--- stderr ---\n{err}\nrc={rc}\n")
    return {"rc": rc, "seconds": round(time.time() - t0, 1), "log": log, "tags": _tags(out)}


def _fin(tool, job, res, extra=None):
    res = {k: v for k, v in res.items() if k not in ("_text", "tags")}
    _audit({"tool": tool, "job": job, "rc": res.get("rc"), "seconds": res.get("seconds"), "ok": res.get("ok"), "verdict": (extra or {}).get("verdict")})
    return json.dumps({**res, **(extra or {})}, ensure_ascii=False)


# ---------- render verification ----------
def verify_render(res, text, gi, rs, sb_root=None, host_root=None):
    """Reject: non-zero exit, no gpu-lease grant, non-NVIDIA GPU, llvmpipe/Mesa/AMD markers anywhere in the log, missing/black/blank views."""
    problems = []
    if res["rc"] != 0: problems.append(f"blender/lease exit code {res['rc']}")
    if "lease" not in res: problems.append("no gpu-lease grant observed")
    if "NVIDIA" not in (gi.get("vendor", "") + gi.get("renderer", "")): problems.append(f"GPU is not NVIDIA: {gi}")
    hits = sorted(set(m.lower() for m in SOFT_GPU.findall(text)))
    if hits: problems.append(f"software/AMD renderer markers in log: {hits}")
    views = rs.get("views", {})
    for v in ("front", "side", "back", "three_quarter"):
        s = views.get(v)
        p = s["path"].replace(sb_root, host_root) if (s and sb_root) else (s or {}).get("path", "")
        if not s or not os.path.exists(p): problems.append(f"view {v} missing")
        elif s["max"] < 0.02 or s["nonblack_fraction"] < 0.02: problems.append(f"view {v} is black")
        elif s.get("std", 1) < 0.003: problems.append(f"view {v} is blank (uniform image, no object visible)")
    return problems


# ---------- tickets ----------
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
    """A queued/running ticket whose worker is gone becomes failed (never stuck in running)."""
    if d.get("status") in ("queued", "running") and not ticket_alive(d):
        if d.get("pid") is None and time.time() - d.get("created", 0) < 30: return d
        d.update(status="failed", finished=time.time(), error="render worker is gone (killed, host restart, or never started)")
        if d.get("holds_access") and d.get("dirname"):
            _access(d["dirname"], -1); d["holds_access"] = False
        _save(d); _audit({"tool": "render_views", "job": d.get("job"), "ticket": d["ticket"], "ok": False, "verdict": "FAIL", "note": "worker gone"})
    return d


def _view(d):
    keep = ("ticket", "kind", "result", "status", "job", "created", "started", "finished", "queue_wait_s", "lease", "verdict", "problems", "gpu", "views", "error", "log", "pid")
    out = {k: d[k] for k in keep if k in d}
    out["ok"] = d.get("status") == "done" and d.get("verdict") == "PASS"
    if d.get("status") in ("queued", "running"): out["hint"] = "poll read_log(ticket=...) until status is done or failed"
    return out


def _launch(state_file):
    me = [sys.executable, os.path.realpath(__file__), "--client", CLIENT, "--worker", state_file]
    scope = ["systemd-run", "--user", "--scope", "--quiet", "-p", f"CPUQuota={WORKER_CPUQUOTA}", "--"] + me
    logf = open(state_file + ".worker.log", "ab")
    p = subprocess.Popen(scope, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, start_new_session=True)
    time.sleep(1.5)
    if p.poll() not in (None, 0):   # scope could not be created: fall back to a plain detached process
        subprocess.Popen(me, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, start_new_session=True)
        return "plain"
    return "systemd-scope"


def leased(d, cmd, out_p, err_p, max_wait, hard):
    """Run a gpu-lease-wrapped command as a child; flip the ticket queued -> running when the lease is granted. -> (rc, out, err, lease)"""
    t0 = time.time(); lease = None
    with open(out_p, "w") as fo, open(err_p, "w") as fe:
        proc = subprocess.Popen(cmd, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL)
        while proc.poll() is None:
            if lease is None:
                m = re.search(r"lease #(\d+) granted.*? after ([\d.]+) s", open(err_p, errors="replace").read())
                if m:
                    lease = {"id": int(m.group(1)), "wait_s": float(m.group(2))}
                    d.update(status="running", lease=lease, queue_wait_s=lease["wait_s"], started=time.time()); _save(d)
            if time.time() - t0 > max_wait + hard: proc.kill(); break
            time.sleep(1)
        rc = proc.wait()
    out, err = open(out_p, errors="replace").read(), open(err_p, errors="replace").read()
    m = re.search(r"lease #(\d+) granted.*? after ([\d.]+) s", err)
    return rc, out, err, ({"id": int(m.group(1)), "wait_s": float(m.group(2))} if m else None)


def _do_render(d, jd, sb, name):
    out_p, err_p = f"{jd}/logs/render_{d['ticket']}.out", f"{jd}/logs/render_{d['ticket']}.err"
    cmd, jd, sb, name = _cmd("render_views", d["job"], "render_views.py", {"outdir": f"{sb}/renders", "resolution": d["resolution"]}, d["blend"], True, 300, d["max_wait"], True)
    rc, out, err, lease = leased(d, cmd, out_p, err_p, d["max_wait"], 330)
    res = {"rc": rc}
    if lease: res["lease"] = lease
    tags = _tags(out); gi = tags.get("GPU_INFO") or {}; rs = tags.get("RENDER_STATS") or {}
    problems = verify_render(res, out + "\n" + err, gi, rs, sb, jd)
    views = rs.get("views", {})
    for v in views.values(): v["path"] = v["path"].replace(sb, jd)
    d.update(status="done" if not problems else "failed", verdict="PASS" if not problems else "FAIL", problems=problems, gpu=gi, views=views,
             lease=lease, queue_wait_s=(lease or {}).get("wait_s"), finished=time.time(), log=out_p,
             error=None if not problems else "; ".join(problems)[:300])


def run_worker(state_file):
    d = json.load(open(state_file))
    d.update(pid=os.getpid(), pid_start=_starttime(os.getpid()), status="queued"); _save(d)
    jd, sb, sb_blend, name = _job(d["job"], d.get("blend", "scene.blend"))
    _access(name, +1); d.update(holds_access=True, dirname=name); _save(d)
    try:
        kind = d.get("kind", "render")
        if kind == "render": _do_render(d, jd, sb, name)
        else:
            import media_tools
            media_tools.run_ticket(sys.modules[__name__], kind, d, jd, sb, name)
    except Exception as e:
        d.update(status="failed", finished=time.time(), error=f"worker error: {type(e).__name__}: {e}"[:300])
    finally:
        if d.get("holds_access"): _access(name, -1); d["holds_access"] = False
        _save(d)
        _audit({"tool": d.get("kind", "render") if d.get("kind", "render") != "render" else "render_views", "job": d["job"], "ticket": d["ticket"], "ok": d["status"] == "done", "verdict": d.get("verdict"),
                "lease": d.get("lease"), "queue_wait_s": d.get("queue_wait_s")})


if "--worker" in argv:
    run_worker(argv[argv.index("--worker") + 1]); sys.exit(0)

from fastmcp import FastMCP
mcp = FastMCP("blender-create")


@mcp.tool()
def scene_info(job: str = "main", blend: str = "scene.blend") -> str:
    """Objects, mesh sizes, units and render engines of job/blend."""
    res = _run("scene_info", job, "scene_info.py", {}, blend)
    if "ok" in res: return _fin("scene_info", job, res)
    return _fin("scene_info", job, res, {"ok": res["rc"] == 0, "scene": res["tags"].get("SCENE_INFO")})


@mcp.tool()
def run_bpy(script: str, job: str = "main", blend: str = "scene.blend", reset: bool = False, timeout: int = 120) -> str:
    """Run a bpy modelling script on the job's .blend (created if missing; reset=true starts empty) and save it. Sandboxed: no network, no GPU, writes only to the job dir. Rendering is blocked here: use render_views."""
    jd, sb, sb_blend, name = _job(job, blend)
    sp = f"{jd}/script_{time.strftime('%H%M%S')}.py"; open(sp, "w").write(script)
    new = not os.path.exists(f"{jd}/{blend}")
    if new:   # Blender cannot open a missing .blend: one bootstrap call saves an empty scene first
        ini = _run("init", job, "init_blend.py", {}, blend, timeout=60, need_blend=False, open_blend=False)
        if ini["rc"] != 0 or not os.path.exists(f"{jd}/{blend}"):
            return _fin("run_bpy", job, ini, {"ok": False, "error": "could not create empty .blend", "hint": "see read_log"})
    res = _run("run_bpy", job, "run_script.py", {"script": sp.replace(TOOL_OUT, "/work/tool_out"), "reset": bool(reset) or new}, blend,
               timeout=max(5, min(600, int(timeout))), need_blend=False)
    r = res["tags"].get("RUN_BPY_RESULT") or {}
    return _fin("run_bpy", job, res, {"ok": res["rc"] == 0 and bool(r.get("ok")), "result": r, "blend": f"{jd}/{blend}",
                                      "hint": None if r.get("ok") else "see read_log for the traceback"})


@mcp.tool()
def audit_mesh(job: str = "main", blend: str = "scene.blend", object: str = "", max_faces: int = 20000) -> str:
    """Mesh QA (topology/isolated, normals via signed volume, duplicate verts 1e-5, validate, faces/n-gons/degenerate, scale/UV). JSON with PASS/FAIL; Error items block."""
    res = _run("audit_mesh", job, "audit_mesh.py", {"object": object or None, "max_faces": int(max_faces)}, blend)
    if "ok" in res: return _fin("audit_mesh", job, res)
    a = res["tags"].get("AUDIT_JSON") or {"verdict": "FAIL", "items": [{"level": "Error", "msg": "audit script produced no result"}]}
    a["items"] = a.get("items", [])[:40]
    json.dump(a, open(f"{TOOL_OUT}/{_name(job)}/audit.json", "w"))
    return _fin("audit_mesh", job, res, {"ok": True, "verdict": a["verdict"], "audit": a})


@mcp.tool()
def render_views(job: str = "main", blend: str = "scene.blend", resolution: int = 512, wait: int = 55) -> str:
    """Render front/side/back/three_quarter PNGs with EEVEE on the RTX 5080. Asynchronous: runs in the background under a gpu-lease BATCH lease and returns the result if done within `wait` s (max 60), else {ticket,status:queued|running}: poll read_log(ticket=...). Fails on software/AMD rendering or black images."""
    jd, sb, sb_blend, name = _job(job, blend)
    if not os.path.exists(f"{jd}/{blend}"): return json.dumps({"ok": False, "error": f"{blend} not found in job '{job}' (create it with run_bpy first)"})
    t = uuid.uuid4().hex[:12]
    d = {"ticket": t, "client": CLIENT, "job": job, "blend": blend, "dirname": name, "resolution": max(64, min(2048, int(resolution))), "max_wait": 1800,
         "status": "queued", "created": time.time(), "pid": None}
    _save(d); how = _launch(_tpath(t)); d["launched_as"] = how
    _audit({"tool": "render_views", "job": job, "ticket": t, "ok": None, "note": f"queued ({how})"})
    end = time.time() + max(0, min(60, int(wait)))
    while time.time() < end:
        time.sleep(1)
        d = _refresh(json.load(open(_tpath(t))))
        if d["status"] in ("done", "failed"): break
    return json.dumps(_view(d), ensure_ascii=False)


@mcp.tool()
def export(job: str = "main", blend: str = "scene.blend", format: str = "glb", name: str = "model") -> str:
    """Export the scene to glb or fbx in the job dir and re-import it to verify (synchronous, no GPU)."""
    if format not in ("glb", "fbx"): return json.dumps({"ok": False, "error": "format must be glb or fbx"})
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name): return json.dumps({"ok": False, "error": "bad name"})
    jd, sb, _, nm = _job(job, blend)
    res = _run("export", job, "export_model.py", {"format": format, "outfile": f"{sb}/exports/{name}.{format}"}, blend)
    if "ok" in res: return _fin("export", job, res)
    e = res["tags"].get("EXPORT_RESULT") or {}
    if e.get("file"): e["file"] = e["file"].replace(sb, jd)
    return _fin("export", job, res, {"ok": res["rc"] == 0 and bool(e.get("reimport_ok")), "export": e})


@mcp.tool()
def read_log(job: str = "main", tool: str = "", tail: int = 40, ticket: str = "") -> str:
    """With ticket: render status (queued|running|done|failed), queue wait, lease id, verdict, image paths. Without: tail of the newest job log (optionally for one tool)."""
    if ticket:
        if not TICKET_RE.fullmatch(ticket) or not os.path.exists(_tpath(ticket)): return json.dumps({"ok": False, "error": "unknown ticket"})
        return json.dumps(_view(_refresh(json.load(open(_tpath(ticket))))), ensure_ascii=False)
    jd, _, _, _ = _job(job)
    fs = sorted((f for f in os.listdir(f"{jd}/logs") if not tool or f.startswith(tool + "_")), key=lambda f: os.path.getmtime(f"{jd}/logs/{f}"))
    if not fs: return json.dumps({"ok": False, "error": "no logs"})
    lines = open(f"{jd}/logs/{fs[-1]}", errors="replace").read().splitlines()
    return json.dumps({"ok": True, "log": f"{jd}/logs/{fs[-1]}", "tail": "\n".join(lines[-max(1, min(200, int(tail))):])}, ensure_ascii=False)


# B2b: FFmpeg media tools (same backend, same job dirs). Loaded only when enabled (marker file or env) -> gated until the red team passed.
if os.environ.get("BLENDER_MCP_MEDIA") == "1" or os.path.exists("/mnt/c/ai_tools/mcp-create/media_enabled"):
    sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
    import media_tools
    media_tools.register(mcp, sys.modules[__name__])


if __name__ == "__main__":
    os.makedirs(STATE_DIR, exist_ok=True)
    mcp.run(show_banner=False)
