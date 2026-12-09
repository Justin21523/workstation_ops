#!/mnt/c/ai_tools/mcp-gateway/venv/bin/python
"""blender-mcp (B2a): slim Blender tools for local agents, stdio FastMCP, one instance per gateway client.
Every Blender call is `blender -b --factory-startup <abs.blend> -P <script>` inside the agent-exec sandbox (no network, /work read-only,
only /work/tool_out/create-<client>/ writable). Render (the only GPU step) is wrapped by `gpu-lease run --class BATCH` and gets
agent-exec --gpu + GPU_LEASE_ACTIVE=1; the log is checked for software rendering / AMD and the images for black frames.
usage: blender_mcp.py --client NAME"""
import json, os, re, subprocess, sys, time
sys.dont_write_bytecode = True
from fastmcp import FastMCP

argv = sys.argv[1:]
CLIENT = argv[argv.index("--client") + 1] if "--client" in argv else "unknown"
if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", CLIENT):
    sys.exit("blender_mcp: bad --client")
RW_NAME = f"create-{CLIENT}"
WORK = "/mnt/c/ai_projects/agent_work"
ROOT = f"{WORK}/tool_out/{RW_NAME}"          # host path (what the sandbox sees as /work/tool_out/<RW_NAME>)
SB_ROOT = f"/work/tool_out/{RW_NAME}"
BLENDER = "/mnt/c/ai_tools/blender/current/blender"
SCRIPTS = "/mnt/c/ai_tools/mcp-create/bpy_scripts"
AUDIT_DIR = "/mnt/c/ai_projects/agent_audit"
GPU_LEASE = os.path.expanduser("~/.local/bin/gpu-lease")
SOFT_GPU = re.compile(r"llvmpipe|mesa|radeon|\bamd\b|r9700|softpipe|swrast", re.I)
JOB_RE, BLEND_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}"), re.compile(r"[A-Za-z0-9_.-]{1,60}\.blend")

mcp = FastMCP("blender-create")


def _setup():
    os.makedirs(ROOT, exist_ok=True)
    subprocess.run(["setfacl", "-m", "u:agent:rwx", ROOT], check=False)
    subprocess.run(["setfacl", "-d", "-m", "u:agent:rwx", ROOT], check=False)


def _audit(rec):
    try:
        os.makedirs(AUDIT_DIR, exist_ok=True)
        with open(f"{AUDIT_DIR}/create_{time.strftime('%Y%m%d')}.jsonl", "a") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "client": CLIENT, **rec}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _job(job, blend="scene.blend"):
    if not JOB_RE.fullmatch(job or ""): raise ValueError("job must match [a-z0-9][a-z0-9_-]{0,31}")
    if not BLEND_RE.fullmatch(blend or ""): raise ValueError("blend must be a plain file name ending in .blend")
    jd = f"{ROOT}/{job}"; os.makedirs(f"{jd}/logs", exist_ok=True)
    return jd, f"{SB_ROOT}/{job}", f"{SB_ROOT}/{job}/{blend}"


def _run(tool, job, script, params, blend="scene.blend", gpu=False, timeout=120, max_wait=600, need_blend=True, open_blend=True):
    jd, sb, sb_blend = _job(job, blend)
    if need_blend and not os.path.exists(f"{jd}/{blend}"):
        return {"ok": False, "error": f"{blend} not found in job '{job}' (create it with run_bpy first)"}, ""
    pf = f".params_{tool}.json"
    json.dump({**params, "blend": sb_blend, "job_dir": sb}, open(f"{jd}/{pf}", "w"))
    inner = [BLENDER, "-b", "--factory-startup", "--disable-autoexec"] + ([sb_blend] if open_blend else []) + ["-P", f"{SCRIPTS}/{script}", "--", f"{sb}/{pf}"]
    cmd = ["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", RW_NAME]
    if gpu: cmd += ["--gpu", "--env", "GPU_LEASE_ACTIVE=1"]
    cmd += ["--timeout", str(timeout), "--"] + inner
    if gpu: cmd = [GPU_LEASE, "run", "--class", "BATCH", "--tag", f"create-{CLIENT}-{job}", "--max-wait", str(max_wait), "--"] + cmd
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + (max_wait if gpu else 0) + 30, stdin=subprocess.DEVNULL)
        out, err, rc = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, err, rc = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "TIMEOUT", -9
    log = f"{jd}/logs/{tool}_{time.strftime('%H%M%S')}.log"
    open(log, "w").write(f"$ {' '.join(cmd)}\n--- stdout ---\n{out}\n--- stderr ---\n{err}\nrc={rc}\n")
    tags = {}
    for line in out.splitlines():
        m = re.match(r"([A-Z_]+) (\{.*\})$", line)
        if m:
            try: tags[m.group(1)] = json.loads(m.group(2))
            except ValueError: pass
    lease = re.search(r"lease #(\d+) granted.*? after ([\d.]+) s", err)
    info = {"rc": rc, "seconds": round(time.time() - t0, 1), "log": log, "tags": tags}
    if lease: info["lease"] = {"id": int(lease.group(1)), "wait_s": float(lease.group(2))}
    info["_text"] = out + "\n" + err
    return info, out + "\n" + err


def _fin(tool, job, res, extra=None):
    res = {k: v for k, v in res.items() if k not in ("_text", "tags")}
    _audit({"tool": tool, "job": job, "rc": res.get("rc"), "seconds": res.get("seconds"), "gpu": "lease" in res, "lease": res.get("lease"),
            "ok": res.get("ok"), "verdict": (extra or {}).get("verdict")})
    return json.dumps({**res, **(extra or {})}, ensure_ascii=False)


@mcp.tool()
def scene_info(job: str = "main", blend: str = "scene.blend") -> str:
    """Objects, mesh sizes, units and render engines of job/blend."""
    res, _ = _run("scene_info", job, "scene_info.py", {}, blend)
    if "ok" in res: return _fin("scene_info", job, res)
    return _fin("scene_info", job, res, {"ok": res["rc"] == 0, "scene": res["tags"].get("SCENE_INFO")})


@mcp.tool()
def run_bpy(script: str, job: str = "main", blend: str = "scene.blend", reset: bool = False, timeout: int = 120) -> str:
    """Run a bpy modelling script on the job's .blend (created if missing; reset=true starts from an empty scene) and save it. Sandboxed: no network, writes only to the job dir, no GPU. Do not render here."""
    jd, sb, sb_blend = _job(job, blend)
    sp = f"{jd}/script_{time.strftime('%H%M%S')}.py"; open(sp, "w").write(script)
    new = not os.path.exists(f"{jd}/{blend}")
    if new:   # Blender cannot open a missing .blend: one bootstrap call saves an empty scene first
        ini, _ = _run("init", job, "init_blend.py", {}, blend, timeout=60, need_blend=False, open_blend=False)
        if ini["rc"] != 0 or not os.path.exists(f"{jd}/{blend}"):
            return _fin("run_bpy", job, ini, {"ok": False, "error": "could not create empty .blend", "hint": "see read_log"})
    res, _ = _run("run_bpy", job, "run_script.py", {"script": sp.replace(ROOT, SB_ROOT), "reset": bool(reset) or new}, blend,
                  timeout=max(5, min(600, int(timeout))), need_blend=False)
    r = res["tags"].get("RUN_BPY_RESULT") or {}
    return _fin("run_bpy", job, res, {"ok": res["rc"] == 0 and bool(r.get("ok")), "result": r, "blend": f"{jd}/{blend}",
                                      "hint": None if r.get("ok") else "see read_log for the traceback"})


@mcp.tool()
def audit_mesh(job: str = "main", blend: str = "scene.blend", object: str = "", max_faces: int = 20000) -> str:
    """Mesh QA (topology/isolated, normals via signed volume, duplicate verts 1e-5, validate, faces/n-gons/degenerate, scale/UV). JSON with PASS/FAIL; Error items block."""
    res, _ = _run("audit_mesh", job, "audit_mesh.py", {"object": object or None, "max_faces": int(max_faces)}, blend)
    if "ok" in res: return _fin("audit_mesh", job, res)
    a = res["tags"].get("AUDIT_JSON") or {"verdict": "FAIL", "items": [{"level": "Error", "msg": "audit script produced no result"}]}
    a["items"] = a.get("items", [])[:40]
    json.dump(a, open(f"{ROOT}/{job}/audit.json", "w"))
    return _fin("audit_mesh", job, res, {"ok": True, "verdict": a["verdict"], "audit": a})


@mcp.tool()
def render_views(job: str = "main", blend: str = "scene.blend", resolution: int = 512) -> str:
    """Render front/side/back/three_quarter PNGs with EEVEE on the RTX 5080 (gpu-lease BATCH). Fails on software/AMD rendering or black images. Queues if the GPU is busy."""
    outdir = f"{SB_ROOT}/{job}/renders"
    res, text = _run("render_views", job, "render_views.py", {"outdir": outdir, "resolution": int(resolution)}, blend, gpu=True, timeout=300)
    if "ok" in res: return _fin("render_views", job, res)
    gi = res["tags"].get("GPU_INFO") or {}; rs = res["tags"].get("RENDER_STATS") or {}
    problems = verify_render(res, text, gi, rs)
    views = rs.get("views", {})
    for v in views.values(): v["path"] = v["path"].replace(SB_ROOT, ROOT)
    return _fin("render_views", job, res, {"ok": not problems, "verdict": "FAIL" if problems else "PASS", "problems": problems, "gpu": gi, "views": views})


def verify_render(res, text, gi, rs):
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
        if not s or not os.path.exists(s["path"].replace(SB_ROOT, ROOT)): problems.append(f"view {v} missing")
        elif s["max"] < 0.02 or s["nonblack_fraction"] < 0.02: problems.append(f"view {v} is black")
        elif s.get("std", 1) < 0.003: problems.append(f"view {v} is blank (uniform image, no object visible)")
    return problems


@mcp.tool()
def export(job: str = "main", blend: str = "scene.blend", format: str = "glb", name: str = "model") -> str:
    """Export the scene to glb or fbx in the job dir and re-import it to verify."""
    if format not in ("glb", "fbx"): return json.dumps({"ok": False, "error": "format must be glb or fbx"})
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name): return json.dumps({"ok": False, "error": "bad name"})
    res, _ = _run("export", job, "export_model.py", {"format": format, "outfile": f"{SB_ROOT}/{job}/exports/{name}.{format}"}, blend)
    if "ok" in res: return _fin("export", job, res)
    e = res["tags"].get("EXPORT_RESULT") or {}
    if e.get("file"): e["file"] = e["file"].replace(SB_ROOT, ROOT)
    return _fin("export", job, res, {"ok": res["rc"] == 0 and bool(e.get("reimport_ok")), "export": e})


@mcp.tool()
def read_log(job: str = "main", tool: str = "", tail: int = 40) -> str:
    """Tail of the newest log in the job (optionally for one tool: run_bpy, audit_mesh, render_views, export, scene_info)."""
    jd, _, _ = _job(job)
    fs = sorted((f for f in os.listdir(f"{jd}/logs") if not tool or f.startswith(tool + "_")), key=lambda f: os.path.getmtime(f"{jd}/logs/{f}"))
    if not fs: return json.dumps({"ok": False, "error": "no logs"})
    lines = open(f"{jd}/logs/{fs[-1]}", errors="replace").read().splitlines()
    return json.dumps({"ok": True, "log": f"{jd}/logs/{fs[-1]}", "tail": "\n".join(lines[-max(1, min(200, int(tail))):])}, ensure_ascii=False)


if __name__ == "__main__":
    _setup()
    mcp.run(show_banner=False)
