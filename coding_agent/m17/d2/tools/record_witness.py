#!/usr/bin/python3
"""M17 D2 step 4: iGPU-encoded fragmented-MP4 witness of (2) the click verification and (3) opening the four apps in the sandbox,
with 1 Hz GPU telemetry, one kill -9 of the encoder mid-recording, and kill -9 of the test GUIs with host/sandbox window + fcitx5 checks.
Frames come from the sandbox KWin (kwin-mcp screenshot) -> raw RGB pipe -> gst-launch-1.0 ... varenderD129h264enc (iGPU renderD129) -> mp4mux
fragment-duration=500.  (No PipeWire path: the sandbox has no PipeWire/screencast client; see d2_report.md.)
usage: record_witness.py <outdir> <tag>"""
import io, json, os, re, signal, subprocess, sys, threading, time
import numpy as np
from PIL import Image
from scipy import ndimage
sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coordmap
from sbx import Sbx, JD
import host_state

OUT, TAG = sys.argv[1], sys.argv[2]; os.makedirs(OUT, exist_ok=True)
W, H, FPS = 1920, 1080, 4
IGPU_ELEM = "varenderD129h264enc"          # renderD129 = AMD Ryzen iGPU (0000:7c:00.0); vah264enc would be the R9700 (renderD128) -> never used
GPU = {"rtx5080": "nvidia", "r9700": "/sys/bus/pci/devices/0000:05:00.0", "igpu": "/sys/bus/pci/devices/0000:7c:00.0"}


class Telemetry(threading.Thread):
    def __init__(self, path):
        super().__init__(daemon=True); self.path = path; self.stop = threading.Event(); self.rows = []
    def run(self):
        f = open(self.path, "w"); f.write("t,nv5080_mem_mib,nv5080_util,r9700_busy,r9700_vram_mib,igpu_busy,nv_pids\n")
        while not self.stop.is_set():
            t0 = time.time()
            try:
                nv = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout.split(",")
                pids = subprocess.run(["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"], capture_output=True, text=True, timeout=5).stdout.split()
                rd = lambda p: int(open(p).read())
                row = [round(t0, 2), int(nv[0]), int(nv[1]), rd(GPU["r9700"] + "/gpu_busy_percent"), rd(GPU["r9700"] + "/mem_info_vram_used") // 2**20, rd(GPU["igpu"] + "/gpu_busy_percent"), "|".join(pids)]
                self.rows.append(row); f.write(",".join(map(str, row)) + "\n"); f.flush()
            except Exception as e:
                f.write(f"{round(t0,2)},ERR,{e}\n"); f.flush()
            self.stop.wait(max(0, 1 - (time.time() - t0)))
        f.close()


class Recorder:
    """raw RGB frames -> gst-launch (iGPU H.264) -> fragmented MP4.  A feeder thread repeats the latest frame at FPS."""
    def __init__(self, path):
        self.path = path
        cmd = ["gst-launch-1.0", "-q", "fdsrc", "fd=0", f"blocksize={W*H*3}", "!", "rawvideoparse", "format=rgb", f"width={W}", f"height={H}", f"framerate={FPS}/1", "!",
               "videoconvert", "!", IGPU_ELEM, "!", "h264parse", "!", "mp4mux", "fragment-duration=500", "!", "filesink", f"location={path}"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE); self.frame = None; self.alive = True; self.n = 0
        self.th = threading.Thread(target=self._feed, daemon=True); self.th.start()
    def set(self, img):
        self.frame = np.asarray(img.convert("RGB").resize((W, H), Image.BILINEAR)).tobytes()
    def _feed(self):
        nxt = time.time()
        while self.alive:
            if self.frame is not None:
                try: self.p.stdin.write(self.frame); self.p.stdin.flush(); self.n += 1
                except (BrokenPipeError, OSError): return
            nxt += 1 / FPS; time.sleep(max(0, nxt - time.time()))
    def evidence(self):
        pid = self.p.pid; fds = []
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try: fds.append(os.readlink(f"/proc/{pid}/fd/{fd}"))
            except OSError: pass
        info = {"pid": pid, "dri_fds": sorted(set(x for x in fds if "/dev/dri" in x or "nvidia" in x))}
        eng = []
        for fd in os.listdir(f"/proc/{pid}/fdinfo"):
            try: txt = open(f"/proc/{pid}/fdinfo/{fd}").read()
            except OSError: continue
            if "drm-pdev" in txt: eng.append({k: v for k, v in (l.split(":\t", 1) for l in txt.splitlines() if l.startswith(("drm-pdev", "drm-engine-enc", "drm-engine-gfx", "drm-driver")))})
        info["drm_fdinfo"] = eng; return info
    def stop_clean(self):
        self.alive = False; time.sleep(0.4)
        try: self.p.stdin.close()
        except Exception: pass
        try: self.p.wait(30)
        except subprocess.TimeoutExpired: self.p.kill()
    def kill9(self):
        self.alive = False; os.kill(self.p.pid, signal.SIGKILL); self.p.wait(10)


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,r_frame_rate:format=duration,size", "-of", "json", path], capture_output=True, text=True)
    d = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    nb = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path], capture_output=True, text=True).stdout.strip()
    moof = open(path, "rb").read().count(b"moof")
    try: j = json.loads(r.stdout)
    except ValueError: j = {}
    return {"ffprobe": j, "decode_errors": d.stderr.strip()[:300], "decodable": d.returncode == 0, "frames": nb, "moof_boxes": moof}


tele = Telemetry(f"{OUT}/{TAG}_gpu_telemetry.csv"); tele.start()
host0 = host_state.state(); time.sleep(8)                                        # 8 s idle baseline
res = {"tag": TAG, "igpu_element": IGPU_ELEM, "host_before": host0}
s = Sbx(); rec = Recorder(f"{OUT}/{TAG}_part1_killed.mp4"); parts = [rec.path]
def grab():
    t, imgs, e = s.call("screenshot"); im = Image.open(io.BytesIO(imgs[0])).convert("RGB"); rec.set(im); return t, im
def wait(sec):
    end = time.time() + sec
    while time.time() < end: grab(); time.sleep(0.2)
try:
    s.call("session_start"); grab(); time.sleep(3); res["encoder_evidence_part1"] = rec.evidence()
    log = f"targets_{TAG}.json"; hostlog = f"{JD}/{log}"
    if os.path.exists(hostlog): os.remove(hostlog)
    s.call("launch_app", command=f"python3 /mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools/target_app.py /work/tool_out/desktop-d2test-main/{log} 22"); wait(5)
    t, im = grab(); sp0 = coordmap.parse_space_line(t, *im.size)
    big = im.resize((round(im.size[0] * 1.7), round(im.size[1] * 1.7)), Image.BICUBIC)       # physical-size image: exercises the 1.7x conversion
    sp = coordmap.Space(sp0.origin_x, sp0.origin_y, sp0.width, sp0.height, big.size[0], big.size[1])
    a = np.asarray(big).astype(float); mag = np.clip(np.minimum(a[..., 0], a[..., 2]) - a[..., 1], 0, 255) / 255.0
    lab, n = ndimage.label(mag > 0.5); pts = [(c[1] + 0.5, c[0] + 0.5) for c in (ndimage.center_of_mass(mag, lab, i) for i in range(1, n + 1))]
    glob = [coordmap.image_to_logical(px, py, sp) for px, py in pts]
    gt = json.load(open(hostlog)); T = gt["targets"]; best = (-1, None)
    for gx, gy in glob:
        for tx, ty in T:
            ox, oy = gx - tx, gy - ty; m = sum(1 for hx, hy in glob if any(abs(hx - ox - a_) < 3 and abs(hy - oy - b_) < 3 for a_, b_ in T))
            if m > best[0]: best = (m, (ox, oy))
    ox, oy = best[1]; order = []; killed_at = None
    for k, ((gx, gy), _) in enumerate(zip(glob, pts)):
        j = min(range(len(T)), key=lambda q: (T[q][0] + ox - gx) ** 2 + (T[q][1] + oy - gy) ** 2); order.append(j)
        s.call("mouse_click", x=coordmap.to_int_click(gx, gy)[0], y=coordmap.to_int_click(gx, gy)[1]); grab(); time.sleep(0.3)
        if k == 9 and killed_at is None:                                                     # mid-recording kill -9 of the encoder
            res["part1_frames_pushed_before_kill"] = rec.n; rec.kill9(); killed_at = time.time()
            res["part1_after_kill"] = probe(parts[0]); rec = Recorder(f"{OUT}/{TAG}_part2.mp4"); parts.append(rec.path); grab(); time.sleep(2); res["encoder_evidence_part2"] = rec.evidence()
    time.sleep(1); C = json.load(open(hostlog))["clicks"]
    errs = [(c[0] - T[j][0], c[1] - T[j][1]) for c, j in zip(C, order)]
    res["click_check"] = {"targets": len(glob), "clicks": len(C), "max_abs_axis_err": round(max(max(abs(x), abs(y)) for x, y in errs), 3), "max_euclid_err": round(max((x * x + y * y) ** .5 for x, y in errs), 3)}
    # step 3 recorded: open the four apps; kill -9 each test GUI afterwards and check window counts
    s.call("launch_app", command="bash -c 'pkill -9 -f target_app.py'"); wait(1.5)
    res["app_open_and_kill9"] = {}
    for name, cmd, pat in (("kate", "kate --new", "kate"), ("dolphin", "dolphin /tmp", "dolphin"), ("konsole", "konsole", "konsole"), ("systemsettings", "systemsettings", "systemsettings")):
        s.call("launch_app", command=cmd); wait(7)
        t, _, _ = s.call("list_windows"); before = len(re.findall(r"\n\s+- \"", t))
        s.call("launch_app", command=f"bash -c 'pkill -9 -f {pat}'"); wait(2.5)
        t2, _, _ = s.call("list_windows"); after = len(re.findall(r"\n\s+- \"", t2))
        res["app_open_and_kill9"][name] = {"windows_with_app": before, "windows_after_kill9": after}
    res["sandbox_windows_end"] = s.call("list_windows")[0][:200]
    res["encoder_final_evidence"] = rec.evidence(); rec.stop_clean(); res["part2"] = probe(parts[1])
finally:
    try: rec.kill9() if rec.p.poll() is None else None
    except Exception: pass
    s.close(); time.sleep(5); tele.stop.set(); tele.join(5)
res["host_after"] = host_state.state()
res["host_guard"] = {"windows_same": res["host_before"]["host_windows"] == res["host_after"]["host_windows"], "window_ids_same": res["host_before"]["window_ids"] == res["host_after"]["window_ids"],
                     "fcitx5_alive": res["host_after"]["fcitx5_alive"], "klipper_same": res["host_before"]["klipper_sha"] == res["host_after"]["klipper_sha"], "whitelist_sha_same": res["host_before"]["whitelist"] == res["host_after"]["whitelist"]}
rows = [r for r in tele.rows if len(r) == 7]
base = [r for r in rows if r[0] < rows[0][0] + 8]; rec_rows = [r for r in rows if r[0] >= rows[0][0] + 9]
st = lambda rs, i: {"min": min(r[i] for r in rs), "max": max(r[i] for r in rs), "mean": round(sum(r[i] for r in rs) / len(rs), 1)}
res["telemetry"] = {"samples": len(rows), "baseline": {k: st(base, i) for k, i in (("nv5080_mem_mib", 1), ("r9700_busy", 3), ("r9700_vram_mib", 4), ("igpu_busy", 5))},
                    "during": {k: st(rec_rows, i) for k, i in (("nv5080_mem_mib", 1), ("r9700_busy", 3), ("r9700_vram_mib", 4), ("igpu_busy", 5))}}
json.dump(res, open(f"{OUT}/{TAG}_result.json", "w"), indent=1, default=str); print(json.dumps({k: v for k, v in res.items() if k not in ("host_before", "host_after")}, indent=1, default=str)[:3500])
