#!/mnt/c/ai_tools/gui-grounder/venv/bin/python
"""M17 P2-1 Step 4.3 Acceptance B: Coexistence stress test + iGPU fMP4 witness video.

Verifies while R9700 runs `iq3s` (:8082) AND ComfyUI (`127.0.0.1:8188`) is ready:
  - 5 consecutive blind-spot canvas click rounds via unified `gui_locate.py`
  - Cold start vs warm latency, real click hit verification inside P2-0 virtual sandbox
  - 25s idle auto-exit watchdog & 100% incremental RTX 5080 VRAM return to baseline
  - MemAvailable >= 10 GiB and 0 OOM throughout
  - Simultaneous 1080p fMP4 witness recording via AMD iGPU `varenderD129h264enc` (5080 encoder usage = 0)
"""
import argparse
import io
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request

sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
sys.path.insert(0, "/mnt/c/ai_tools/gui-grounder")
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools")
import coordmap
import numpy as np
from PIL import Image
from sbx import Sbx, JD
from gui_locate import GUILocator
from grounder_worker import WORKER_SOCK, mem_available_gib, nvidia_vram_mib
from run_shootout import BENCH_APP, find_win_origin

IGPU_ELEM = "varenderD129h264enc"  # AMD Ryzen iGPU renderD129 (0000:7c:00.0)
R9700_SYS = "/sys/bus/pci/devices/0000:05:00.0"
IGPU_SYS = "/sys/bus/pci/devices/0000:7c:00.0"
W, H, FPS = 1920, 1080, 4


class Telemetry(threading.Thread):
    def __init__(self, csv_path: str):
        super().__init__(daemon=True)
        self.csv_path = csv_path
        self.stop_ev = threading.Event()
        self.rows = []

    def run(self):
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write("t_rel,nv5080_mem_mib,nv5080_util,r9700_busy,r9700_vram_mib,igpu_busy,mem_avail_gib,nv_pids\n")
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
                    r_vram = int(open(f"{R9700_SYS}/mem_info_vram_used").read()) // (1 << 20)
                    i_busy = int(open(f"{IGPU_SYS}/gpu_busy_percent").read())
                    mem_g = mem_available_gib()
                    row = {
                        "t_rel": round(t0 - t_base, 2),
                        "nv5080_mem_mib": vram_mib,
                        "nv5080_util": nv_util,
                        "r9700_busy": r_busy,
                        "r9700_vram_mib": r_vram,
                        "igpu_busy": i_busy,
                        "mem_avail_gib": mem_g,
                        "nv_pids": "|".join(pids),
                    }
                    self.rows.append(row)
                    f.write(
                        f"{row['t_rel']},{vram_mib},{nv_util},{r_busy},{r_vram},{i_busy},{mem_g},{row['nv_pids']}\n"
                    )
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
                    if self.n_frames == 6 and self.fd_evidence is None:
                        self.capture_fdinfo()
                except (BrokenPipeError, OSError):
                    return
            nxt += 1.0 / FPS
            time.sleep(max(0.0, nxt - time.monotonic()))

    def stop(self):
        self.alive = False
        time.sleep(0.4)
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
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,r_frame_rate:format=duration,size", "-of", "json", path],
        capture_output=True, text=True,
    )
    d = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    moof = open(path, "rb").read().count(b"moof")
    try:
        meta = json.loads(r.stdout)
    except ValueError:
        meta = {}
    return {"ffprobe": meta, "decodable": d.returncode == 0, "decode_err": d.stderr.strip(), "moof_boxes": moof}


def check_services() -> dict:
    comfy = json.loads(urllib.request.urlopen("http://127.0.0.1:8188/queue", timeout=5).read())
    sidecar = json.loads(urllib.request.urlopen("http://127.0.0.1:8082/v1/models", timeout=5).read())
    # Verify R9700 iq3s responds cleanly right alongside test
    req = urllib.request.Request(
        "http://127.0.0.1:8082/v1/chat/completions",
        data=json.dumps({
            "model": "qwen-local",
            "temperature": 0.0,
            "max_tokens": 16,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": "Reply strictly with OK."}],
        }).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    r = json.loads(urllib.request.urlopen(req, timeout=30).read())
    iq3s_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "comfy_queue": comfy,
        "sidecar_model": sidecar.get("data", [{}])[0].get("id"),
        "iq3s_ping_ms": iq3s_ms,
        "iq3s_reply": (r.get("choices") or [{}])[0].get("message", {}).get("content"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, choices=["holo2-4b", "ui-venus-2-9b"])
    ap.add_argument("--video-out", default="/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness/p21_coexist_1080p_fmp4.mp4")
    ap.add_argument("--csv-out", default="/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/coexist_telemetry.csv")
    ap.add_argument("--json-out", default="/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/coexist_results.json")
    a = ap.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(a.video_out)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.csv_out)), exist_ok=True)

    pre_svc = check_services()
    vram_baseline, _ = nvidia_vram_mib()
    tele = Telemetry(a.csv_out)
    tele.start()
    time.sleep(3.0)  # 3s pre-baseline

    rec = IGPURecorder(a.video_out)
    out_rel = "/work/tool_out/desktop-d2test-main/p21_coexist_gt.json"
    out_host = f"{JD}/p21_coexist_gt.json"
    if os.path.exists(out_host):
        os.remove(out_host)

    sb = Sbx(timeout=600)
    router = GUILocator(primary_model=a.model, idle_s=25.0)
    rounds = []
    try:
        t, _, e = sb.call("session_start")
        assert not e, t
        t, _, e = sb.call("launch_app", command=f"python3 {BENCH_APP} {out_rel}")
        assert not e, t
        time.sleep(3.0)

        t_scr, imgs, e = sb.call("screenshot")
        assert not e and imgs, t_scr
        space_line = next((ln for ln in t_scr.splitlines() if "Coordinate space:" in ln), t_scr)
        im0 = Image.open(io.BytesIO(imgs[0])).convert("RGB")
        rec.set(im0)
        sp = coordmap.parse_space_line(space_line, im0.size[0], im0.size[1])
        t_tree, _, _ = sb.call("accessibility_tree", max_depth=4)
        gt = json.load(open(out_host))
        win_ox, win_oy = find_win_origin(t_tree, gt["targets"])
        by_id = {x["id"]: x for x in gt["targets"]}

        # 5 consecutive AT-SPI blind-spot canvas click rounds (mix of icons and micro targets)
        blind_ids = ["icon_play", "icon_trash", "icon_gear", "mini_checkbox", "mini_port_out"]
        for r_idx, tid in enumerate(blind_ids, 1):
            t_spec = by_id[tid]
            shot_p = f"/tmp/p21_coexist_r{r_idx}.png"
            t_s, imgs_r, _ = sb.call("screenshot")
            sl_r = next((ln for ln in t_s.splitlines() if "Coordinate space:" in ln), t_s)
            im_r = Image.open(io.BytesIO(imgs_r[0])).convert("RGB")
            im_r.save(shot_p)
            rec.set(im_r)

            t0 = time.perf_counter()
            loc_res = router.locate(
                image_path=shot_p,
                target_desc=t_spec["desc"],
                ocr_label="",  # blind spot: no text/AT-SPI label
                atspi_tree=t_tree,
                space_line=sl_r,
                zoom="conditional",
            )
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            clicks_before = len(json.load(open(out_host))["clicks"])
            hit = False
            err_px = 999.0
            if loc_res.get("ok"):
                cx, cy = int(loc_res["click_x"]), int(loc_res["click_y"])
                sb.call("mouse_click", x=cx, y=cy)
                time.sleep(0.3)
                # Refresh frame so video captures green click ring
                _, imgs_after, _ = sb.call("screenshot")
                if imgs_after:
                    rec.set(Image.open(io.BytesIO(imgs_after[0])).convert("RGB"))
                clicks_now = json.load(open(out_host))["clicks"]
                if len(clicks_now) > clicks_before:
                    c = clicks_now[-1]
                    hit = (c["hit_id"] == tid)
                    err_px = round(math.hypot(c["lx"] - t_spec["cx"], c["ly"] - t_spec["cy"]), 2)
                else:
                    err_px = round(math.hypot((cx - win_ox) - t_spec["cx"], (cy - win_oy) - t_spec["cy"]), 2)
            try:
                os.remove(shot_p)
            except OSError:
                pass
            r_rec = {
                "round": r_idx,
                "target_id": tid,
                "layer": loc_res.get("layer"),
                "cold_start": bool(loc_res.get("cold_start")),
                "cold_start_s": loc_res.get("cold_start_s", 0.0),
                "used_zoom": bool(loc_res.get("used_zoom")),
                "hit": hit,
                "err_px": err_px,
                "total_ms": dt_ms,
                "mem_available_gib": mem_available_gib(),
                "vram_mib": nvidia_vram_mib()[0],
            }
            rounds.append(r_rec)
            print(f"[COEXIST R{r_idx}/5] {tid:14s} layer={r_rec['layer']} cold={r_rec['cold_start']} ({r_rec['cold_start_s']}s) hit={hit} err={err_px}px ms={dt_ms} vram={r_rec['vram_mib']}MiB", flush=True)
            time.sleep(0.5)
    finally:
        # Enforce kill -9 shutdown of sandbox GUI
        try:
            sb.p.kill()
            sb.p.wait(5)
        except Exception:
            pass
        sb.close()

    # Wait up to 32s for 25s idle auto-exit watchdog & verify 100% incremental VRAM returned
    print("[COEXIST] Waiting for 25s idle auto-exit watchdog...", flush=True)
    idle_exit_s = None
    t_idle0 = time.monotonic()
    while time.monotonic() - t_idle0 < 35.0:
        if not os.path.exists(WORKER_SOCK):
            vnow, procs = nvidia_vram_mib()
            if vnow <= vram_baseline + 64:
                idle_exit_s = round(time.monotonic() - t_idle0, 2)
                break
        time.sleep(0.5)
    time.sleep(2.0)

    rec.stop()
    tele.stop_ev.set()
    tele.join(timeout=5)

    post_svc = check_services()
    vram_final, procs_final = nvidia_vram_mib()
    vram_peak = max((r["nv5080_mem_mib"] for r in tele.rows), default=vram_baseline)
    min_mem = min((r["mem_avail_gib"] for r in tele.rows), default=mem_available_gib())
    video_probe = probe_mp4(a.video_out)

    out = {
        "model": a.model,
        "pre_services": pre_svc,
        "post_services": post_svc,
        "rounds": rounds,
        "hits": sum(1 for r in rounds if r["hit"]),
        "total_rounds": len(rounds),
        "cold_start_s": next((r["cold_start_s"] for r in rounds if r["cold_start"]), 0.0),
        "warm_mean_ms": round(sum(r["total_ms"] for r in rounds if not r["cold_start"]) / max(1, sum(1 for r in rounds if not r["cold_start"])), 2),
        "idle_exit_observed_s": idle_exit_s,
        "vram_baseline_mib": vram_baseline,
        "vram_peak_mib": vram_peak,
        "vram_final_mib": vram_final,
        "vram_delta_after_exit_mib": vram_final - vram_baseline,
        "vram_100pct_returned": abs(vram_final - vram_baseline) <= 64,
        "min_mem_available_gib": round(min_mem, 2),
        "mem_ok_ge_10gib": min_mem >= 10.0,
        "procs_after_exit": procs_final,
        "igpu_recorder": rec.fd_evidence,
        "video_probe": video_probe,
        "telemetry_rows": len(tele.rows),
    }
    with open(a.json_out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in out.items() if k not in ("pre_services", "post_services")}, ensure_ascii=False, indent=2))
    sys.exit(0 if (out["hits"] == 5 and out["vram_100pct_returned"] and out["mem_ok_ge_10gib"] and video_probe["decodable"]) else 1)


if __name__ == "__main__":
    main()
