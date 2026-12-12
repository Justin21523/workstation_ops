#!/mnt/c/ai_tools/gui-grounder/venv/bin/python
"""M17 P2-3 Step 2 (Acceptance C): Cross-App Long Chain Execution with Fault Injection & Self-Healing."""
import argparse
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
sys.path.insert(0, "/mnt/c/ai_tools/gui-grounder")
sys.path.insert(0, "/mnt/c/ai_tools/app-adapters")
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools")

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from sbx import Sbx, JD
from base import ThemeGuard
from kdenlive_adapter import generate_mlt_kdenlive, MELT_BIN, FFMPEG_BIN, VAAPI_DEV
from discord_formatter import paginate_discord_message, chunk_embed_fields, SAFE_ALLOWED_MENTIONS


def _load_mod(name: str, pkg_dir: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(pkg_dir, "__init__.py"), submodule_search_locations=[pkg_dir])
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


lt = _load_mod("long_task", "/mnt/c/ai_tools/long-task")
sec = _load_mod("security_layers", "/mnt/c/ai_tools/security-layers")

BLENDER_BIN = "/mnt/c/ai_tools/blender/current/blender"

TASK_SPEC_HTML = """<!doctype html>
<html lang="zh-Hant">
<head><meta charset="utf-8"><title>P23 Long-Chain 3D + Video Spec</title>
<style>
  body { background:#0f172a; color:#f1f5f9; font-family:sans-serif; padding:40px; }
  .box { background:#1e293b; border:2px solid #3b82f6; border-radius:12px; padding:24px; max-width:760px; }
  code { background:#0f172a; padding:2px 6px; border-radius:4px; color:#38bdf8; }
</style>
</head>
<body>
  <div class="box">
    <h1>M17 P2-3 長鏈路任務規格單 (Acceptance C)</h1>
    <p id="specJson" data-spec='{"scene_name":"p23_cobalt_duo","primary_rgb":[0.15,0.45,0.95],"accent_rgb":[0.95,0.62,0.12],"video_duration_s":4}'>
      場景名稱：<code>p23_cobalt_duo</code>｜主色：Cobalt Blue｜副色：Amber｜輸出時長：<code>4s</code>
    </p>
    <p id="statusLine">任務狀態：SPEC_READY_FOR_CDP</p>
  </div>
</body>
</html>
"""

CDP_EXTRACT_RUNNER = r'''import base64, http.client, json, os, socket, struct, subprocess, sys, time

html_url, out_json = sys.argv[1], sys.argv[2]
prof = "/tmp/p23_brave_chain_prof"
os.makedirs(prof, exist_ok=True)
cmd = [
    "/usr/bin/brave-browser", "--ozone-platform=wayland", "--no-sandbox",
    "--disable-dev-shm-usage", "--disable-gpu", "--password-store=basic",
    "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
    "--remote-debugging-port=9224", "--remote-debugging-address=127.0.0.1",
    f"--user-data-dir={prof}", "--window-size=1280,800", html_url,
]
p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
target = None
for _ in range(45):
    try:
        c = http.client.HTTPConnection("127.0.0.1", 9224, timeout=2)
        c.request("GET", "/json")
        pages = [x for x in json.loads(c.getresponse().read().decode()) if x.get("type") == "page" and "webSocketDebuggerUrl" in x]
        if pages:
            target = pages[0]
            break
    except Exception:
        time.sleep(0.25)
assert target, "CDP target unavailable"

rest = target["webSocketDebuggerUrl"].split("ws://", 1)[1]
hp, path = rest.split("/", 1)
host, port = hp.split(":")
s = socket.create_connection((host, int(port)), timeout=10)
key = base64.b64encode(os.urandom(16)).decode()
s.sendall(f"GET /{path} HTTP/1.1\r\nHost: {hp}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
buf = b""
while b"\r\n\r\n" not in buf:
    buf += s.recv(4096)

def ws_eval(expr, mid=1):
    raw = json.dumps({"id": mid, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True}}).encode()
    mask = os.urandom(4)
    n = len(raw)
    hdr = bytearray([0x81])
    if n < 126: hdr.append(0x80 | n)
    elif n < 65536: hdr.extend([0x80 | 126, (n >> 8) & 0xff, n & 0xff])
    else: hdr.extend([0x80 | 127, *struct.pack(">Q", n)])
    hdr.extend(mask)
    s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(raw)))
    while True:
        h = s.recv(2)
        ln = h[1] & 0x7f
        if ln == 126: ln = struct.unpack(">H", s.recv(2))[0]
        elif ln == 127: ln = struct.unpack(">Q", s.recv(8))[0]
        body = b""
        while len(body) < ln:
            body += s.recv(ln - len(body))
        if (h[0] & 0x0f) == 8:
            raise EOFError
        msg = json.loads(body.decode())
        if msg.get("id") == mid:
            return msg.get("result", {}).get("result", {}).get("value")

res = None
for i in range(1, 20):
    val = ws_eval("JSON.stringify({raw: document.body.innerText, spec: document.getElementById('specJson')?.dataset?.spec || ''})", i)
    if val:
        obj = json.loads(val)
        if obj.get("spec"):
            res = obj
            break
    time.sleep(0.25)
assert res, "Spec missing from DOM"
with open(out_json, "w", encoding="utf-8") as f:
    json.dump({"spec": json.loads(res["spec"]), "dom_text": res["raw"]}, f, ensure_ascii=False, indent=2)
time.sleep(2.5)
p.kill()
p.wait(5)
'''

BLENDER_SCRIPT = r'''import bpy, bmesh, json, math, os, sys
args = sys.argv[sys.argv.index("--") + 1:]
out_dir, spec_path, mode = args[0], args[1], args[2]  # mode: "full" | "restore_angle2"
spec = json.load(open(spec_path))
snap_blend = os.path.join(out_dir, "scene.before_edit.blend")
work_blend = os.path.join(out_dir, "scene_work.blend")

if mode == "restore_angle2":
    bpy.ops.wm.open_mainfile(filepath=work_blend)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.save_as_mainfile(filepath=snap_blend)
    bpy.ops.mesh.primitive_plane_add(size=12.0, location=(0, 0, 0))
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(-1.4, 0, 1.0))
    c = bpy.context.active_object; c.name = "CobaltCube"
    mc = bpy.data.materials.new("MatPrimary"); mc.use_nodes = True
    mc.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*spec["primary_rgb"], 1.0)
    c.data.materials.append(mc)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, segments=24, ring_count=16, location=(1.5, 0.3, 1.0))
    sp = bpy.context.active_object; sp.name = "AmberSphere"
    ms = bpy.data.materials.new("MatAccent"); ms.use_nodes = True
    ms.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*spec["accent_rgb"], 1.0)
    sp.data.materials.append(ms)
    bpy.ops.object.light_add(type="SUN", location=(5, -5, 8))
    bpy.context.active_object.data.energy = 4.5
    bpy.ops.object.light_add(type="AREA", location=(-4, -4, 5))
    bpy.context.active_object.data.energy = 300.0
    w = bpy.data.worlds.new("World"); bpy.context.scene.world = w; w.use_nodes = True
    w.node_tree.nodes["Background"].inputs["Color"].default_value = (0.09, 0.12, 0.18, 1.0)
    bpy.ops.wm.save_as_mainfile(filepath=work_blend)

sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"
sc.render.resolution_x = 1280
sc.render.resolution_y = 720
sc.render.image_settings.file_format = "PNG"
cam = bpy.data.objects.get("P23Cam")
if cam is None:
    cd = bpy.data.cameras.new("P23Cam"); cam = bpy.data.objects.new("P23Cam", cd); sc.collection.objects.link(cam)
sc.camera = cam

from mathutils import Vector
def look_at(pos):
    cam.location = Vector(pos)
    cam.rotation_euler = (Vector((0.0, 0.0, 0.9)) - cam.location).to_track_quat("-Z", "Y").to_euler()

if mode != "restore_angle2":
    look_at((5.5, -5.5, 4.0))
    sc.render.filepath = os.path.join(out_dir, "angle1.png")
    bpy.ops.render.render(write_still=True)

look_at((-5.2, -4.8, 3.6))
sc.render.filepath = os.path.join(out_dir, "angle2.png")
bpy.ops.render.render(write_still=True)
'''


def emit_frame(frame_out: str | None, img: Image.Image | None = None, banner: str = "", status: str = ""):
    if not frame_out:
        return
    base = img.convert("RGB").resize((1920, 1080), Image.BILINEAR) if img is not None else Image.new("RGB", (1920, 1080), (15, 23, 42))
    if banner or status:
        dr = ImageDraw.Draw(base)
        dr.rectangle([0, 0, 1920, 96], fill=(15, 23, 42))
        dr.rectangle([0, 96, 1920, 100], fill=(59, 130, 246))
        dr.text((28, 18), banner, fill=(248, 250, 252))
        if status:
            dr.text((28, 54), status, fill=(134, 239, 172))
    tmp = frame_out + ".tmp.png"
    base.save(tmp)
    os.replace(tmp, frame_out)


def run_acceptance_c(frame_out: str | None = None) -> dict:
    t0 = time.perf_counter()
    tg = ThemeGuard()
    work_host = "/tmp/p23_long_chain"
    shutil.rmtree(work_host, ignore_errors=True)
    os.makedirs(work_host, exist_ok=True)
    sbx_dir = f"{JD}/p23_chain"
    shutil.rmtree(sbx_dir, ignore_errors=True)
    os.makedirs(sbx_dir, exist_ok=True)

    ledger = lt.TaskStateLedger("/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p23/ledger_run", "p23_accept_c", reset=True)
    breaker = lt.LoopBreaker(threshold=3)
    verifier = lt.CommitBoundaryVerifier()

    steps_def = [
        ("s1_brave_spec", "Extract spec via Brave CDP + PerceptFence", []),
        ("s2_dolphin_archive", "Archive spec + gio trash + Dolphin GUI", ["s1_brave_spec"]),
        ("s3_blender_selfheal", "Blender render + Fault #1 rollback self-heal", ["s2_dolphin_archive"]),
        ("s4_kdenlive_loopbreak", "Kdenlive/melt VA-API + Fault #2 LoopBreaker", ["s3_blender_selfheal"]),
        ("s5_discord_summary", "Safe Discord paginator + CommitBoundary check", ["s4_kdenlive_loopbreak"]),
    ]
    for sid, title, deps in steps_def:
        ledger.register_step(sid, title, deps)

    stage_metrics = {}

    # === STAGE 1: Brave CDP -> PerceptFence -> Verifier ===
    ledger.start_step("s1_brave_spec")
    with open(f"{sbx_dir}/spec.html", "w", encoding="utf-8") as f:
        f.write(TASK_SPEC_HTML)
    with open(f"{sbx_dir}/cdp_extract.py", "w", encoding="utf-8") as f:
        f.write(CDP_EXTRACT_RUNNER)
    cdp_out = f"{sbx_dir}/cdp_spec.json"
    spec_host = os.path.join(work_host, "spec.json")

    sb = Sbx(timeout=180)
    try:
        sb.call("session_start")
        sb.call("launch_app", command="python3 /work/tool_out/desktop-d2test-main/p23_chain/cdp_extract.py file:///work/tool_out/desktop-d2test-main/p23_chain/spec.html /work/tool_out/desktop-d2test-main/p23_chain/cdp_spec.json")
        for _ in range(40):
            if os.path.isfile(cdp_out):
                break
            time.sleep(0.25)
        time.sleep(0.8)
        _, imgs, _ = sb.call("screenshot")
        if imgs:
            emit_frame(frame_out, Image.open(io.BytesIO(imgs[0])), "Acceptance C | Stage 1: Brave CDP Spec Extraction", "PerceptFence + TaskStateLedger verifying DOM spec")
    finally:
        try:
            sb.p.kill(); sb.p.wait(5)
        except Exception:
            pass
        sb.close()

    cdp_raw = json.load(open(cdp_out, encoding="utf-8"))
    pf_res = sec.redact_text(cdp_raw["dom_text"])
    with open(spec_host, "w", encoding="utf-8") as f:
        json.dump({**cdp_raw["spec"], "sanitized_dom_preview": pf_res.sanitized_text}, f, indent=2, ensure_ascii=False)
    rep1 = verifier.verify_boundary("stage1_brave_spec", [
        lambda: verifier.check_file_nonempty(spec_host, 20),
        lambda: verifier.check_json_keys(spec_host, ["scene_name", "primary_rgb", "accent_rgb", "video_duration_s"]),
    ])
    ledger.mark_done("s1_brave_spec", rep1, {"spec_path": spec_host})
    stage_metrics["s1"] = {"passed": rep1.passed, "preservation_ratio": pf_res.preservation_ratio}

    # === STAGE 2: Dolphin / CLI Archive + Checkpoint ===
    ledger.start_step("s2_dolphin_archive")
    bundle_dir = os.path.join(sbx_dir, "bundle")
    os.makedirs(bundle_dir, exist_ok=True)
    shutil.copy2(spec_host, os.path.join(bundle_dir, "spec.json"))
    tmp_junk = os.path.join(bundle_dir, "stale_draft.tmp")
    with open(tmp_junk, "w") as f:
        f.write("stale")
    subprocess.run(["gio", "trash", tmp_junk], check=True)
    ckpt2 = os.path.join(bundle_dir, "bundle_checkpoint.json")
    with open(ckpt2, "w", encoding="utf-8") as f:
        json.dump({"archived_spec": "spec.json", "spec_sha256": lt.verifier.file_sha256(os.path.join(bundle_dir, "spec.json"))}, f, indent=2)
    ledger.record_checkpoint("s2_dolphin_archive", ckpt2, {"bundle_dir": bundle_dir})

    sb = Sbx(timeout=120)
    try:
        sb.call("session_start")
        sb.call("launch_app", command="XDG_SESSION_TYPE=wayland QT_QPA_PLATFORM=wayland dolphin /work/tool_out/desktop-d2test-main/p23_chain/bundle")
        time.sleep(2.2)
        _, d_imgs, _ = sb.call("screenshot")
        if d_imgs:
            emit_frame(frame_out, Image.open(io.BytesIO(d_imgs[0])), "Acceptance C | Stage 2: Dolphin Workspace Archive", "Bundle archived + gio trash cleanup + checkpoint saved")
    finally:
        try:
            sb.p.kill(); sb.p.wait(5)
        except Exception:
            pass
        sb.close()

    rep2 = verifier.verify_boundary("stage2_dolphin_archive", [
        lambda: verifier.check_file_nonempty(os.path.join(bundle_dir, "spec.json")),
        lambda: verifier.check_file_nonempty(ckpt2),
    ])
    ledger.mark_done("s2_dolphin_archive", rep2)
    stage_metrics["s2"] = {"passed": rep2.passed, "junk_trashed": not os.path.exists(tmp_junk)}

    # === STAGE 3: Blender 4.5.17 + FAULT INJECTION #1 (missing/broken angle2 -> ReTRAIL -> rollback self-heal) ===
    ledger.start_step("s3_blender_selfheal")
    bl_dir = os.path.join(work_host, "blender")
    os.makedirs(bl_dir, exist_ok=True)
    bl_py = os.path.join(bl_dir, "run_bl.py")
    with open(bl_py, "w") as f:
        f.write(BLENDER_SCRIPT)
    subprocess.run([BLENDER_BIN, "-b", "--factory-startup", "--python", bl_py, "--", bl_dir, spec_host, "full"], check=True, capture_output=True, text=True, timeout=60)
    snap_blend = os.path.join(bl_dir, "scene.before_edit.blend")
    ledger.record_checkpoint("s3_blender_selfheal", snap_blend)

    a1, a2 = os.path.join(bl_dir, "angle1.png"), os.path.join(bl_dir, "angle2.png")
    # FAULT INJECTION #1: delete angle2.png & corrupt angle2 write permissions temporarily to simulate mid-run failure
    os.remove(a2)
    with open(a2, "wb") as f:
        f.write(b"")  # 0-byte corrupted file
    os.chmod(a2, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)  # 0444 read-only broken target

    rep3_fail = verifier.verify_boundary("stage3_fault_check", [
        lambda: verifier.check_image_nonblank(a1),
        lambda: verifier.check_image_nonblank(a2),
    ])
    assert not rep3_fail.passed, "Injected fault #1 should have failed boundary check"
    ledger.record_failure_belief(
        "s3_blender_selfheal",
        "angle2.png corrupted (0 bytes, mode 0444)",
        "chmod/remove corrupt file, restore from scene.before_edit.blend/scene_work.blend checkpoint, re-render angle2",
    )
    emit_frame(frame_out, Image.open(a1), "Acceptance C | Stage 3: FAULT INJECTED #1 Detected!", "Verifier caught 0-byte/0444 angle2.png -> ReTRAIL belief + Rollback initiated")
    time.sleep(1.5)

    # Self-heal rollback & re-render angle2
    ledger.mark_rolled_back("s3_blender_selfheal", snap_blend, "Fault #1 auto-recovery")
    ledger.start_step("s3_blender_selfheal")
    os.chmod(a2, 0o644)
    os.remove(a2)
    subprocess.run([BLENDER_BIN, "-b", "--factory-startup", "--python", bl_py, "--", bl_dir, spec_host, "restore_angle2"], check=True, capture_output=True, text=True, timeout=60)

    rep3_ok = verifier.verify_boundary("stage3_selfheal_done", [
        lambda: verifier.check_file_nonempty(snap_blend, 1000),
        lambda: verifier.check_image_nonblank(a1),
        lambda: verifier.check_image_nonblank(a2),
    ])
    ledger.mark_done("s3_blender_selfheal", rep3_ok, {"angle1": a1, "angle2": a2})
    emit_frame(frame_out, Image.open(a2), "Acceptance C | Stage 3: Blender Self-Healed PASS", "Restored checkpoint & re-rendered angle2.png cleanly")
    time.sleep(1.5)
    stage_metrics["s3"] = {"fault_detected": True, "retrail_beliefs": len(ledger.steps["s3_blender_selfheal"].retrail_beliefs), "healed_passed": rep3_ok.passed}

    # === STAGE 4: Kdenlive/MLT-7 + iGPU VA-API + FAULT INJECTION #2 (3x identical failure -> LoopBreaker -> fallback profile) ===
    ledger.start_step("s4_kdenlive_loopbreak")
    kd_dir = os.path.join(work_host, "kdenlive")
    os.makedirs(kd_dir, exist_ok=True)
    mlt_p = generate_mlt_kdenlive(a1, a2, os.path.join(kd_dir, "chain.kdenlive"))
    broken_mp4 = os.path.join(kd_dir, "broken.mp4")

    loop_decisions = []
    tripped = None
    for attempt_idx in range(1, 5):
        # Intentionally invoke invalid consumer vcodec -> guaranteed real non-zero melt rc
        r_bad = subprocess.run(
            [MELT_BIN, mlt_p, "-consumer", f"avformat:{broken_mp4}", "vcodec=invalid_codec_p23"],
            capture_output=True, text=True, timeout=20,
        )
        out_valid = (r_bad.returncode == 0 and os.path.isfile(broken_mp4) and os.path.getsize(broken_mp4) > 1000)
        err_sig = "ok" if out_valid else "melt_consumer_failed:invalid_codec_no_valid_output"
        dec = breaker.observe("melt_render", b"broken_consumer_profile", error_sig=err_sig, fallback_action="switch_libx264_plus_vaapi_renderD129")
        loop_decisions.append({"attempt": attempt_idx, "rc": r_bad.returncode, "out_valid": out_valid, "triggered": dec.triggered, "reason": dec.reason})
        if dec.triggered:
            tripped = dec
            ledger.mark_loop_broken("s4_kdenlive_loopbreak", dec.reason)
            emit_frame(frame_out, Image.open(a1), "Acceptance C | Stage 4: FAULT #2 LoopBreaker TRIPPED on Attempt 3!", f"{dec.reason} -> switching to fallback VA-API renderD129")
            time.sleep(1.5)
            break

    assert tripped is not None and tripped.triggered and len(loop_decisions) == 3, f"Expected LoopBreaker on attempt 3: {loop_decisions}"

    # Switch to verified fallback strategy: melt libx264 CPU + ffmpeg VA-API renderD129 (0 MB RTX 5080)
    ledger.start_step("s4_kdenlive_loopbreak")
    raw_mp4 = os.path.join(kd_dir, "melt_cpu.mp4")
    final_mp4 = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness/p23_chain_output.mp4"
    subprocess.run([MELT_BIN, mlt_p, "-consumer", f"avformat:{raw_mp4}", "vcodec=libx264", "acodec=none", "preset=ultrafast"], check=True, capture_output=True, timeout=60)
    subprocess.run([FFMPEG_BIN, "-y", "-v", "error", "-vaapi_device", VAAPI_DEV, "-i", raw_mp4, "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", final_mp4], check=True, capture_output=True, timeout=60)

    rep4 = verifier.verify_boundary("stage4_kdenlive_vaapi_qc", [lambda: verifier.check_video_qc(final_mp4, min_duration_s=3.8)])
    ledger.mark_done("s4_kdenlive_loopbreak", rep4, {"final_mp4": final_mp4})
    stage_metrics["s4"] = {"loop_breaker_attempts": loop_decisions, "healed_mp4_passed": rep4.passed, "qc": rep4.checks[0].value}

    # === STAGE 5: Discord Safe Formatter + Commit-Boundary Total Acceptance ===
    ledger.start_step("s5_discord_summary")
    summary_text = (
        f"# M17 P2-3 Long-Chain Self-Heal Report\n"
        f"- Scene: `{cdp_raw['spec']['scene_name']}`\n"
        f"- Fault #1 (Blender missing/0444 angle2.png): ReTRAIL belief logged + rolled back to `scene.before_edit.blend` -> PASS\n"
        f"- Fault #2 (Melt 3x invalid codec): LoopBreaker tripped at attempt 3 -> switched to AMD iGPU VA-API `renderD129` -> PASS\n"
        f"```json\n{json.dumps(stage_metrics, indent=2, ensure_ascii=False)}\n```\n"
        + ("- Padding line to ensure multi-page / embed validation.\n" * 35)
    )
    pages = paginate_discord_message(summary_text, max_len=1900)
    embed = {
        "title": "M17 P2-3 Chain Complete",
        "fields": chunk_embed_fields([
            {"name": "Status", "value": "ALL 5 STAGES DONE"},
            {"name": "Video SHA256", "value": lt.verifier.file_sha256(final_mp4)[:16]},
        ]),
        "allowed_mentions": dict(SAFE_ALLOWED_MENTIONS),
    }
    discord_out = os.path.join(work_host, "discord_summary.json")
    with open(discord_out, "w", encoding="utf-8") as f:
        json.dump({"pages": pages, "embed": embed}, f, indent=2, ensure_ascii=False)

    rep5 = verifier.verify_boundary("stage5_final_commit", [
        lambda: verifier.check_file_nonempty(discord_out),
        lambda: verifier.check_video_qc(final_mp4, min_duration_s=3.8),
        lambda: lt.VerifyCheck("allowed_mentions_safe", all(p["allowed_mentions"] == {"parse": []} for p in pages) and embed["allowed_mentions"] == {"parse": []}, "parse=[] enforced"),
        lambda: lt.VerifyCheck("all_prev_done", all(ledger.steps[s].status == lt.StepStatus.DONE for s, _, _ in steps_def[:-1]), "stages 1-4 DONE"),
    ])
    ledger.mark_done("s5_discord_summary", rep5, {"discord_out": discord_out})
    stage_metrics["s5"] = {"passed": rep5.passed, "pages_count": len(pages), "per_step_vlm_critic_used": rep5.per_step_vlm_critic_used}

    # Test ledger resume integrity (load from disk)
    reloaded = lt.TaskStateLedger("/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p23/ledger_run", "p23_accept_c")
    all_done = all(reloaded.steps[s].status == lt.StepStatus.DONE for s, _, _ in steps_def)
    tchk = tg.verify()

    res = {
        "acceptance": "C_long_chain_selfheal",
        "passed": bool(all_done and tchk["ok"]),
        "duration_s": round(time.perf_counter() - t0, 2),
        "all_steps_done": all_done,
        "stages": stage_metrics,
        "ledger_path": ledger.ledger_path,
        "events_path": ledger.events_path,
        "output_mp4": final_mp4,
        "theme_guard": tchk,
    }
    res_p = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p23/long_chain_results.json"
    with open(res_p, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    emit_frame(frame_out, Image.open(a2), "Acceptance C | ALL 5 STAGES DONE", f"Fault #1 ReTRAIL + Fault #2 LoopBreaker Self-Healed in {res['duration_s']}s")
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--frame-out", default="")
    args = ap.parse_args()
    out = run_acceptance_c(args.frame_out or None)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    sys.exit(0 if out["passed"] else 1)
