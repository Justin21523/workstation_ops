#!/mnt/c/ai_tools/gui-grounder/venv/bin/python
"""M17 P2-2 Step 4: Cross-App iGPU (varenderD129h264enc) 1080p 15fps fMP4 witness + 25s Holo2-4B VRAM return test."""
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
sys.path.insert(0, "/mnt/c/ai_tools/gui-grounder")
sys.path.insert(0, "/mnt/c/ai_tools/app-adapters")
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools")

import numpy as np
from PIL import Image, ImageDraw
from sbx import Sbx, JD
from base import ThemeGuard
from gui_locate import GUILocator
from grounder_worker import WORKER_SOCK, mem_available_gib, nvidia_vram_mib

IGPU_ELEM = "varenderD129h264enc"
R9700_SYS = "/sys/bus/pci/devices/0000:05:00.0"
IGPU_SYS = "/sys/bus/pci/devices/0000:7c:00.0"
W, H, FPS = 1920, 1080, 15


class Telemetry(threading.Thread):
    def __init__(self, csv_path: str):
        super().__init__(daemon=True)
        self.csv_path = csv_path
        self.stop_ev = threading.Event()
        self.rows = []

    def run(self):
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write("t_rel,nv5080_mem_mib,nv5080_util,r9700_busy,igpu_busy,mem_avail_gib,nv_pids\n")
            t_base = time.monotonic()
            while not self.stop_ev.is_set():
                t0 = time.monotonic()
                try:
                    nv = subprocess.run(
                        ["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
                        capture_output=True, text=True, timeout=5,
                    ).stdout.strip().split(",")
                    vram_mib = int(nv[0].strip())
                    nv_util = int(nv[1].strip())
                    pids = subprocess.run(
                        ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"],
                        capture_output=True, text=True, timeout=5,
                    ).stdout.split()
                    r_busy = int(open(f"{R9700_SYS}/gpu_busy_percent").read())
                    i_busy = int(open(f"{IGPU_SYS}/gpu_busy_percent").read())
                    mem_g = mem_available_gib()
                    row = {
                        "t_rel": round(t0 - t_base, 2),
                        "nv5080_mem_mib": vram_mib,
                        "nv5080_util": nv_util,
                        "r9700_busy": r_busy,
                        "igpu_busy": i_busy,
                        "mem_avail_gib": mem_g,
                        "nv_pids": "|".join(pids),
                    }
                    self.rows.append(row)
                    f.write(f"{row['t_rel']},{vram_mib},{nv_util},{r_busy},{i_busy},{mem_g},{row['nv_pids']}\n")
                    f.flush()
                except Exception as ex:
                    f.write(f"{round(t0 - t_base, 2)},ERR,{ex}\n")
                    f.flush()
                self.stop_ev.wait(max(0.0, 1.0 - (time.monotonic() - t0)))


class IGPURecorder:
    def __init__(self, out_mp4: str):
        self.out_mp4 = out_mp4
        cmd = [
            "gst-launch-1.0", "-q", "fdsrc", "fd=0", f"blocksize={W * H * 3}",
            "!", "rawvideoparse", "format=rgb", f"width={W}", f"height={H}", f"framerate={FPS}/1",
            "!", "videoconvert", "!", IGPU_ELEM, "!", "h264parse",
            "!", "mp4mux", "fragment-duration=500", "!", "filesink", f"location={out_mp4}",
        ]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self.frame = None
        self.alive = True
        self.n_frames = 0
        self.fd_evidence = None
        self.th = threading.Thread(target=self._feed, daemon=True)
        self.th.start()

    def set(self, img: Image.Image):
        self.frame = np.asarray(img.convert("RGB").resize((W, H), Image.BILINEAR)).tobytes()

    def capture_fdinfo(self):
        pid = self.p.pid
        eng = []
        try:
            for fn in os.listdir(f"/proc/{pid}/fdinfo"):
                txt = open(f"/proc/{pid}/fdinfo/{fn}").read()
                if "drm-pdev" in txt:
                    eng.append({
                        k: v for k, v in (
                            ln.split(":\t", 1) for ln in txt.splitlines()
                            if ln.startswith(("drm-pdev", "drm-engine-enc", "drm-driver"))
                        )
                    })
        except OSError:
            pass
        self.fd_evidence = {"pid": pid, "drm_fdinfo": eng}

    def _feed(self):
        nxt = time.monotonic()
        while self.alive:
            if self.frame is not None:
                try:
                    self.p.stdin.write(self.frame)
                    self.p.stdin.flush()
                    self.n_frames += 1
                    if self.n_frames == 10 and self.fd_evidence is None:
                        self.capture_fdinfo()
                except (BrokenPipeError, OSError):
                    return
            nxt += 1.0 / FPS
            time.sleep(max(0.0, nxt - time.monotonic()))

    def stop(self):
        self.alive = False
        time.sleep(0.35)
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
            self.p.kill()


def probe_mp4(path: str) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,r_frame_rate,avg_frame_rate:format=duration,size", "-of", "json", path],
        capture_output=True, text=True,
    )
    d = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    moof = open(path, "rb").read().count(b"moof")
    try:
        meta = json.loads(r.stdout)
    except ValueError:
        meta = {}
    return {"ffprobe": meta, "decodable": d.returncode == 0, "decode_err": d.stderr.strip(), "moof_boxes": moof}


ICON_PAGE_HTML = """<!doctype html>
<html lang="zh-Hant">
<head><meta charset="utf-8"><title>P22 Witness Holo2-4B Icon Click</title>
<style>
  body { background:#111827; color:#f3f4f6; font-family:sans-serif; margin:48px; }
  .card { background:#1f2937; border:1px solid #374151; border-radius:12px; padding:28px; width:640px; }
  #starBtn {
    width:72px; height:72px; border-radius:14px; border:2px solid #93c5fd;
    background:#2563eb; color:#ffffff; cursor:pointer; display:inline-flex;
    align-items:center; justify-content:center; margin-top:16px;
  }
  #statusBadge { margin-top:20px; padding:10px 14px; border-radius:8px; background:#374151; font-size:18px; }
</style>
</head>
<body>
  <div class="card">
    <h1>M17 P2-2 Cross-App Live Witness (1.7x Wayland Sandbox)</h1>
    <p>L3 Holo2-4B Vision Grounding Target (No Text Label Button):</p>
    <button id="starBtn" aria-label="" title="" onclick="window.__HIT__=true;document.getElementById('statusBadge').textContent='STATUS: STAR_CLICKED_BY_HOLO2_4B';document.getElementById('statusBadge').style.background='#065f46';">
      <svg width="40" height="40" viewBox="0 0 24 24" fill="#fde047" stroke="#ffffff" stroke-width="1.5">
        <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>
      </svg>
    </button>
    <div id="statusBadge">STATUS: WAITING_FOR_GUI_CLICK</div>
  </div>
</body>
</html>
"""


def main():
    os.makedirs("/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness", exist_ok=True)
    os.makedirs("/tmp/p22_witness", exist_ok=True)
    video_out = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness/p22_apps_1080p15_fmp4.mp4"
    csv_out = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p22/witness_telemetry.csv"
    res_out = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p22/witness_results.json"

    tg = ThemeGuard()
    vram_baseline, _ = nvidia_vram_mib()
    nv_enc_check = subprocess.run(
        ["nvidia-smi", "--query-gpu=encoder.stats.sessionCount,encoder.stats.averageFps", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=5,
    ).stdout.strip()

    tele = Telemetry(csv_out)
    tele.start()
    time.sleep(2.0)

    rec = IGPURecorder(video_out)
    # Initial banner frame while sandbox starts
    init_im = Image.new("RGB", (W, H), (17, 24, 39))
    d = ImageDraw.Draw(init_im)
    d.text((80, 80), "M17 P2-2 Cross-App Live Witness (AMD iGPU varenderD129h264enc, 1080p 15fps fMP4)", fill=(243, 244, 246))
    rec.set(init_im)

    work = f"{JD}/p22_witness"
    os.makedirs(work, exist_ok=True)
    html_p = f"{work}/icon_target.html"
    with open(html_p, "w", encoding="utf-8") as f:
        f.write(ICON_PAGE_HTML)

    sb = Sbx(timeout=240)
    holo_res = None
    holo_call_done_t = None
    brave_badge_clicked = False
    try:
        sb.call("session_start")

        # 1. Brave isolated sandbox + Holo2-4B L3 visual click (NO OCR text on star button)
        brave_cmd = (
            "/usr/bin/brave-browser --ozone-platform=wayland --no-sandbox --disable-dev-shm-usage "
            "--disable-gpu --password-store=basic --no-first-run --no-default-browser-check "
            "--user-data-dir=/tmp/p22_witness_brave --window-size=1280,820 "
            "file:///work/tool_out/desktop-d2test-main/p22_witness/icon_target.html"
        )
        sb.call("launch_app", command=brave_cmd)
        time.sleep(2.5)

        t_scr, imgs, _ = sb.call("screenshot")
        space_line = next((ln for ln in t_scr.splitlines() if "Coordinate space:" in ln), t_scr)
        im_brave = Image.open(io.BytesIO(imgs[0])).convert("RGB")
        rec.set(im_brave)
        shot_brave = "/tmp/p22_witness/brave_before.png"
        im_brave.save(shot_brave)

        loc = GUILocator(primary_model="holo2-4b", idle_s=25)
        holo_res = loc.locate(
            image_path=shot_brave,
            target_desc="the blue square button containing a yellow star icon",
            ocr_label="",
            space_line=space_line,
            allow_gpu_grounder=True,
        )
        holo_call_done_t = time.monotonic()
        print("HOLO2_4B_LOCATE:", json.dumps(holo_res, ensure_ascii=False), flush=True)

        if holo_res.get("ok"):
            sb.call("mouse_click", x=int(holo_res["click_x"]), y=int(holo_res["click_y"]))
            time.sleep(1.2)
            _, imgs2, _ = sb.call("screenshot")
            if imgs2:
                im2 = Image.open(io.BytesIO(imgs2[0])).convert("RGB")
                rec.set(im2)
                im2.save("/tmp/p22_witness/brave_after.png")
                # Also verify click via RapidOCR on statusBadge text
                ocr_badge = loc.ocr.locate("/tmp/p22_witness/brave_after.png", "STAR_CLICKED_BY_HOLO2_4B")
                brave_badge_clicked = bool(ocr_badge.get("found"))
            time.sleep(1.8)

        # 2. LibreOffice Calc kf6 Wayland live frame
        ods_src = f"{JD}/p22_lo/calc.ods"
        if os.path.isfile(ods_src):
            sb.call("launch_app", command="SAL_USE_VCLPLUGIN=kf6 XDG_SESSION_TYPE=wayland QT_QPA_PLATFORM=wayland HOME=/tmp/p22_wlo soffice --norestore --nofirststartwizard /work/tool_out/desktop-d2test-main/p22_lo/calc.ods")
            for _ in range(8):
                time.sleep(0.5)
                _, li, _ = sb.call("screenshot")
                if li:
                    rec.set(Image.open(io.BytesIO(li[0])).convert("RGB"))

        # 3. Dolphin KDE Wayland live frame
        sb.call("launch_app", command="XDG_SESSION_TYPE=wayland QT_QPA_PLATFORM=wayland dolphin /work/tool_out/desktop-d2test-main")
        for _ in range(6):
            time.sleep(0.5)
            _, di, _ = sb.call("screenshot")
            if di:
                rec.set(Image.open(io.BytesIO(di[0])).convert("RGB"))
    finally:
        try:
            sb.p.kill()
            sb.p.wait(5)
        except Exception:
            pass
        sb.close()

    # 4. Show Step 2/3 rendered outputs during remaining 25s Holo2-4B idle countdown & verify VRAM returns to baseline
    stills = [
        "/tmp/p22_step2/blender/blender_angle1.png",
        "/tmp/p22_step2/blender/blender_angle2.png",
        "/tmp/p22_step2/godot/p22_godot_shot.png",
        "/tmp/p22_step2/threejs/threejs_webgl.png",
        "/tmp/p22_step3/kdenlive/p22_kdenlive_gui.png",
        "/tmp/p22_step3/discord/p22_discord_l3_mock.png",
    ]
    avail_stills = [p for p in stills if os.path.isfile(p)]
    still_idx = 0
    vram_returned = False
    idle_exit_elapsed_s = None
    deadline = (holo_call_done_t or time.monotonic()) + 38.0
    while time.monotonic() < deadline:
        if avail_stills:
            rec.set(Image.open(avail_stills[still_idx % len(avail_stills)]).convert("RGB"))
            still_idx += 1
        time.sleep(2.0)
        v_now, _ = nvidia_vram_mib()
        sock_alive = os.path.exists(WORKER_SOCK)
        if not sock_alive and v_now <= vram_baseline:
            vram_returned = True
            idle_exit_elapsed_s = round(time.monotonic() - (holo_call_done_t or time.monotonic()), 2)
            time.sleep(1.5)
            break

    rec.stop()
    tele.stop_ev.set()
    tele.join(timeout=5)

    vram_after_exit, _ = nvidia_vram_mib()
    mem_min = min((r["mem_avail_gib"] for r in tele.rows), default=mem_available_gib())
    vram_peak = max((r["nv5080_mem_mib"] for r in tele.rows), default=vram_baseline)
    nv_enc_after = subprocess.run(
        ["nvidia-smi", "--query-gpu=encoder.stats.sessionCount,encoder.stats.averageFps", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=5,
    ).stdout.strip()
    probe = probe_mp4(video_out)
    tchk = tg.verify()

    # Mirror to 6TB backup
    ts = time.strftime("%Y%m%d_%H%M%S")
    mirror_dir = f"/mnt/backup6tb/m17_witness_p22_{ts}"
    os.makedirs(mirror_dir, exist_ok=True)
    shutil.copy2(video_out, os.path.join(mirror_dir, os.path.basename(video_out)))
    kden_mp4 = "/tmp/p22_step3/kdenlive/p22_kdenlive_rendered.mp4"
    if os.path.isfile(kden_mp4):
        shutil.copy2(kden_mp4, os.path.join(mirror_dir, os.path.basename(kden_mp4)))
    subprocess.run(["bash", "-c", f"cd '{mirror_dir}' && sha256sum *.mp4 > SHA256SUMS.txt"], check=True)
    chk_mirror = subprocess.run(["bash", "-c", f"cd '{mirror_dir}' && sha256sum -c SHA256SUMS.txt"], capture_output=True, text=True)

    summary = {
        "vram_baseline_mib": vram_baseline,
        "vram_peak_mib": vram_peak,
        "vram_after_exit_mib": vram_after_exit,
        "vram_delta_after_exit_mib": vram_after_exit - vram_baseline,
        "vram_returned_100pct": vram_returned and (vram_after_exit <= vram_baseline),
        "idle_exit_elapsed_s": idle_exit_elapsed_s,
        "mem_avail_min_gib": round(mem_min, 2),
        "holo2_4b_locate": holo_res,
        "brave_star_badge_clicked": brave_badge_clicked,
        "igpu_fdinfo": rec.fd_evidence,
        "nv_encodersessions_before": nv_enc_check,
        "nv_encodersessions_after": nv_enc_after,
        "video_path": video_out,
        "video_probe": probe,
        "mirror_dir": mirror_dir,
        "mirror_sha256_check": chk_mirror.stdout.strip(),
        "mirror_sha256_ok": chk_mirror.returncode == 0,
        "theme_guard": tchk,
    }
    with open(res_out, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
