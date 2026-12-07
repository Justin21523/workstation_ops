#!/usr/bin/env python3
"""Orchestrator for ONE short-lived GPU worker. Does NOT import torch. Pins RTX 5080 by PCI bus id, waits for an idle
ComfyUI queue (<=20 min), samples VRAM/MemAvailable, checks VRAM returns to baseline after exit (5 s and 30 s)."""
import json, subprocess, sys, time, os, urllib.request
VENV_PY = "/mnt/c/ai_tools/rag/venv/bin/python"
def smi():
    o = subprocess.check_output(["nvidia-smi", "--query-gpu=index,pci.bus_id,name,memory.used", "--format=csv,noheader,nounits"], text=True)
    return [[x.strip() for x in l.split(",")] for l in o.strip().splitlines()]
def gpu_5080():
    for idx, bus, name, used in smi():
        if "5080" in name: return idx, bus, int(used)
    sys.exit("RTX 5080 not found")
def memavail_kib():
    for l in open("/proc/meminfo"):
        if l.startswith("MemAvailable"): return int(l.split()[1])
def used_mib(bus):
    for idx, b, name, used in smi():
        if b == bus: return int(used)
def queue_idle():
    try:
        q = json.load(urllib.request.urlopen("http://127.0.0.1:8188/queue", timeout=5)); return not q["queue_running"] and not q["queue_pending"]
    except Exception: return False
def run(name, worker, job_json, out_prefix, rec_dir):
    t_wait = time.time()
    while not queue_idle():
        if time.time() - t_wait > 1200: sys.exit("STOP: ComfyUI queue busy > 20 min")
        time.sleep(15)
    idx, bus, base = gpu_5080()
    env = {**os.environ, "CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": idx, "TOKENIZERS_PARALLELISM": "false", "HF_HUB_OFFLINE": "1"}
    mem0 = memavail_kib(); t0 = time.time()
    p = subprocess.Popen([VENV_PY, worker, job_json, out_prefix], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    peak = base; mem_min = mem0
    while p.poll() is None:
        peak = max(peak, used_mib(bus) or 0); mem_min = min(mem_min, memavail_kib()); time.sleep(0.4)
    out = p.stdout.read(); t_exit = time.time()
    rc = p.returncode
    after5 = None
    time.sleep(max(0, 5 - (time.time() - t_exit))); after5 = used_mib(bus)
    back30 = None
    while time.time() - t_exit <= 30:
        u = used_mib(bus)
        if u <= base + 64: back30 = round(time.time() - t_exit, 1); break
        time.sleep(1)
    rec = {"name": name, "rc": rc, "gpu_index": idx, "pci_bus": bus, "vram_baseline_mib": base, "vram_peak_mib": peak,
           "elapsed_s": round(t_exit - t0, 1), "memavail_before_kib": mem0, "memavail_min_kib": mem_min, "memavail_after_kib": memavail_kib(),
           "vram_after_5s_mib": after5, "vram_back_to_baseline_s": back30, "vram_after_5s_ok": after5 is not None and after5 <= base + 64,
           "comfy_idle_at_start": True, "worker_stdout_tail": out[-1500:]}
    json.dump(rec, open(f"{rec_dir}/worker_{name}.json", "w"), indent=1)
    print(json.dumps({k: rec[k] for k in rec if k != "worker_stdout_tail"}))
    if rc != 0: print(out[-3000:]); sys.exit("STOP: worker failed (OOM?)")
    if back30 is None: sys.exit("STOP: VRAM did not return to baseline within 30 s")
if __name__ == "__main__":
    run(*sys.argv[1:6])
