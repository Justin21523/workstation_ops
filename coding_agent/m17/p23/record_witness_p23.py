#!/mnt/c/ai_tools/gui-grounder/venv/bin/python
"""M17 P2-3 Step 4: Live AMD iGPU (varenderD129h264enc) 1080p 15fps fMP4 witness orchestrator + 6TB mirror."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import numpy as np
from PIL import Image, ImageDraw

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
            f.write("t_rel,nv5080_mem_mib,nv5080_util,r9700_busy,igpu_busy,mem_avail_gib\n")
            t0 = time.monotonic()
            while not self.stop_ev.is_set():
                ts = time.monotonic()
                try:
                    nv = subprocess.run(
                        ["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
                        capture_output=True, text=True, timeout=5,
                    ).stdout.strip().split(",")
                    vram, util = int(nv[0].strip()), int(nv[1].strip())
                    rb = int(open(f"{R9700_SYS}/gpu_busy_percent").read())
                    ib = int(open(f"{IGPU_SYS}/gpu_busy_percent").read())
                    ma = 0.0
                    for ln in open("/proc/meminfo"):
                        if ln.startswith("MemAvailable:"):
                            ma = round(int(ln.split()[1]) / (1024 * 1024), 2)
                            break
                    r = {"t_rel": round(ts - t0, 2), "nv5080_mem_mib": vram, "nv5080_util": util, "r9700_busy": rb, "igpu_busy": ib, "mem_avail_gib": ma}
                    self.rows.append(r)
                    f.write(f"{r['t_rel']},{vram},{util},{rb},{ib},{ma}\n")
                    f.flush()
                except Exception as ex:
                    f.write(f"{round(ts - t0, 2)},ERR,{ex}\n")
                    f.flush()
                self.stop_ev.wait(max(0.0, 1.0 - (time.monotonic() - ts)))


class LiveFrameIGPURecorder:
    def __init__(self, out_mp4: str, frame_path: str):
        self.out_mp4 = out_mp4
        self.frame_path = frame_path
        cmd = [
            "gst-launch-1.0", "-q", "fdsrc", "fd=0", f"blocksize={W * H * 3}",
            "!", "rawvideoparse", "format=rgb", f"width={W}", f"height={H}", f"framerate={FPS}/1",
            "!", "videoconvert", "!", IGPU_ELEM, "!", "h264parse",
            "!", "mp4mux", "fragment-duration=500", "!", "filesink", f"location={out_mp4}",
        ]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        im = Image.new("RGB", (W, H), (15, 23, 42))
        ImageDraw.Draw(im).text((80, 80), "M17 P2-3 Acceptance C (Self-Heal) + Acceptance E (Red-Team) Live Witness", fill=(248, 250, 252))
        self.cur_bytes = np.asarray(im).tobytes()
        self.last_mtime = 0.0
        self.alive = True
        self.n_frames = 0
        self.fd_evidence = None
        self.th = threading.Thread(target=self._loop, daemon=True)
        self.th.start()

    def _capture_fdinfo(self):
        pid = self.p.pid
        eng = []
        try:
            for fn in os.listdir(f"/proc/{pid}/fdinfo"):
                txt = open(f"/proc/{pid}/fdinfo/{fn}").read()
                if "drm-pdev" in txt:
                    eng.append({k: v for k, v in (ln.split(":\t", 1) for ln in txt.splitlines() if ln.startswith(("drm-pdev", "drm-engine-enc", "drm-driver")))})
        except OSError:
            pass
        self.fd_evidence = {"pid": pid, "drm_fdinfo": eng}

    def _loop(self):
        nxt = time.monotonic()
        while self.alive:
            try:
                if os.path.isfile(self.frame_path):
                    mt = os.path.getmtime(self.frame_path)
                    if mt > self.last_mtime:
                        self.last_mtime = mt
                        self.cur_bytes = np.asarray(Image.open(self.frame_path).convert("RGB").resize((W, H), Image.BILINEAR)).tobytes()
            except Exception:
                pass
            try:
                self.p.stdin.write(self.cur_bytes)
                self.p.stdin.flush()
                self.n_frames += 1
                if self.n_frames == 12 and self.fd_evidence is None:
                    self._capture_fdinfo()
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


def main():
    p23_dir = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/p23"
    wit_dir = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness"
    os.makedirs(wit_dir, exist_ok=True)
    video_out = os.path.join(wit_dir, "p23_selfheal_redteam_1080p15_fmp4.mp4")
    csv_out = os.path.join(p23_dir, "witness_telemetry.csv")
    frame_out = "/tmp/p23_live_frame.png"
    if os.path.exists(frame_out):
        os.remove(frame_out)

    enc_before = subprocess.run(["nvidia-smi", "--query-gpu=encoder.stats.sessionCount,encoder.stats.averageFps", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout.strip()
    tele = Telemetry(csv_out)
    tele.start()
    rec = LiveFrameIGPURecorder(video_out, frame_out)

    py = "/mnt/c/ai_tools/gui-grounder/venv/bin/python"
    r_c = subprocess.run([py, "-B", os.path.join(p23_dir, "run_long_chain_selfheal.py"), "--frame-out", frame_out], capture_output=True, text=True, timeout=240)
    print("ACCEPTANCE_C_RC:", r_c.returncode, flush=True)
    if r_c.returncode != 0:
        print("ACCEPTANCE_C_STDERR:", r_c.stderr[-800:], flush=True)

    r_e = subprocess.run([py, "-B", os.path.join(p23_dir, "run_security_redteam.py"), "--frame-out", frame_out], capture_output=True, text=True, timeout=180)
    print("ACCEPTANCE_E_RC:", r_e.returncode, flush=True)
    if r_e.returncode != 0:
        print("ACCEPTANCE_E_STDERR:", r_e.stderr[-800:], flush=True)

    time.sleep(1.5)
    rec.stop()
    tele.stop_ev.set()
    tele.join(timeout=5)
    if os.path.exists(frame_out):
        os.remove(frame_out)

    enc_after = subprocess.run(["nvidia-smi", "--query-gpu=encoder.stats.sessionCount,encoder.stats.averageFps", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout.strip()
    pr = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,r_frame_rate,avg_frame_rate:format=duration,size", "-of", "json", video_out], capture_output=True, text=True)
    dec = subprocess.run(["ffmpeg", "-v", "error", "-i", video_out, "-f", "null", "-"], capture_output=True, text=True)
    moof = open(video_out, "rb").read().count(b"moof")

    ts = time.strftime("%Y%m%d_%H%M%S")
    mirror_dir = f"/mnt/backup6tb/m17_witness_p23_{ts}"
    os.makedirs(mirror_dir, exist_ok=True)
    shutil.copy2(video_out, os.path.join(mirror_dir, os.path.basename(video_out)))
    chain_mp4 = os.path.join(wit_dir, "p23_chain_output.mp4")
    if os.path.isfile(chain_mp4):
        shutil.copy2(chain_mp4, os.path.join(mirror_dir, os.path.basename(chain_mp4)))
    subprocess.run(["bash", "-c", f"cd '{mirror_dir}' && sha256sum *.mp4 > SHA256SUMS.txt"], check=True)
    chk = subprocess.run(["bash", "-c", f"cd '{mirror_dir}' && sha256sum -c SHA256SUMS.txt"], capture_output=True, text=True)

    vram_vals = [r["nv5080_mem_mib"] for r in tele.rows]
    mem_vals = [r["mem_avail_gib"] for r in tele.rows]
    summary = {
        "acceptance_c_rc": r_c.returncode,
        "acceptance_e_rc": r_e.returncode,
        "nv5080_vram_min_mib": min(vram_vals) if vram_vals else None,
        "nv5080_vram_max_mib": max(vram_vals) if vram_vals else None,
        "mem_avail_min_gib": min(mem_vals) if mem_vals else None,
        "nv_encodersessions_before": enc_before,
        "nv_encodersessions_after": enc_after,
        "igpu_fdinfo": rec.fd_evidence,
        "video_path": video_out,
        "ffprobe": json.loads(pr.stdout) if pr.returncode == 0 else {},
        "decodable": dec.returncode == 0,
        "moof_boxes": moof,
        "mirror_dir": mirror_dir,
        "mirror_sha256_check": chk.stdout.strip(),
        "mirror_sha256_ok": chk.returncode == 0,
    }
    with open(os.path.join(p23_dir, "witness_results.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    sys.exit(0 if (r_c.returncode == 0 and r_e.returncode == 0 and summary["decodable"] and summary["mirror_sha256_ok"]) else 1)


if __name__ == "__main__":
    main()
