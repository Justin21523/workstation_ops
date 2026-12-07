"""C2: hot GPU worker online -> img-gen -> worker must exit <1 s after ComfyUI's queue turns non-empty, VRAM released, image succeeds."""
import subprocess, json, time, os, sys, urllib.request, glob, pynvml
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); import wq
E = "/mnt/c/ai_projects/workstation_ops/m14/m14_4/evidence"; run = sys.argv[1]
pynvml.nvmlInit(); h = None
for i in range(pynvml.nvmlDeviceGetCount()):
    d = pynvml.nvmlDeviceGetHandleByIndex(i)
    if "5080" in str(pynvml.nvmlDeviceGetName(d)): h = d
def procs(): return {p.pid: (p.usedGpuMemory or 0) / 2**20 for p in pynvml.nvmlDeviceGetComputeRunningProcesses(h)}
def used(): return pynvml.nvmlDeviceGetMemoryInfo(h).used / 2**20
def queue():
    try: q = json.load(urllib.request.urlopen("http://127.0.0.1:8188/queue", timeout=1)); return len(q["queue_running"]) + len(q["queue_pending"])
    except Exception: return -1
S = "/run/user/1000/rag-qworker-gpu.sock"
time.sleep(1)
r = wq.q(S, {"op": "search", "query": "harbor pier at dawn", "k": 3, "rerank": True}); print("hot query:", r["mode"], r["rerank_applied"], r["timing"])
pid = int(subprocess.check_output(["pgrep", "-nf", "^/mnt/c/ai_tools/rag/venv/bin/python /mnt/c/ai_tools/rag/rag-mcp/qworker.py --mode gpu"]).split()[0])
before = {"worker_pid": pid, "worker_vram_mib": round(procs().get(pid, 0)), "used_mib": round(used())}; print(before)
imgdir = f"{E}/C2_img_{run}"; os.makedirs(imgdir, exist_ok=True)
t_launch = time.time()
img = subprocess.Popen(["img-gen", "--engine", "qwen-turbo", "--prompt", "a lighthouse on a green cliff at sunrise, 3D animated film style, C2 preempt test", "--seed", "8811", "--size", "1024x1024", "--out", imgdir, "--name", f"c2{run}"],
                       stdout=open(f"{E}/C2_imggen_{run}.log", "w"), stderr=subprocess.STDOUT)
t_q = t_gone = t_vram = t_used = None; base_used = before["used_mib"] - before["worker_vram_mib"]
while time.time() - t_launch < 90 and (t_gone is None or t_vram is None):
    now = time.time()
    if t_q is None and queue() > 0: t_q = now
    if t_gone is None and not os.path.exists(f"/proc/{pid}"): t_gone = now
    if t_vram is None and pid not in procs(): t_vram = now
    time.sleep(0.01)
rc = img.wait()
ev = {"before": before, "t_launch_to_queue_nonempty_s": None if t_q is None else round(t_q - t_launch, 3),
      "queue_nonempty_to_worker_gone_s": None if (t_q is None or t_gone is None) else round(t_gone - t_q, 3),
      "queue_nonempty_to_worker_vram_released_s": None if (t_q is None or t_vram is None) else round(t_vram - t_q, 3),
      "worker_gone": t_gone is not None, "worker_vram_released": t_vram is not None, "imggen_rc": rc, "images": sorted(glob.glob(imgdir + "/*.png")),
      "imggen_tail": open(f"{E}/C2_imggen_{run}.log").read().strip().splitlines()[-1]}
time.sleep(1)
for l in open(sorted(glob.glob("/mnt/c/ai_projects/agent_audit/gpu_lease_*.jsonl"))[-1]):
    j = json.loads(l)
    if j["t"] >= t_launch - 1 and j["event"] in ("preempt_detect", "sigterm", "lease_pids_gone", "vram_back_to_baseline", "preempt_done", "sigkill"):
        ev.setdefault("lease_audit", []).append({k: j.get(k) for k in ("event", "trigger", "after_term_s", "sigkill_needed", "detect_to_sigterm_s", "sigterm_to_pids_gone_s", "sigterm_to_vram_back_s", "used_mib")})
ev["sigkill_seen"] = any(e["event"] == "sigkill" for e in ev.get("lease_audit", []))
json.dump(ev, open(f"{E}/C2_{run}.json", "w"), indent=1); print(json.dumps(ev, indent=1))
