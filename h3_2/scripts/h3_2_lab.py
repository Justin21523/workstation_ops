#!/usr/bin/env python3
"""H3-2 dialogue-garble lab: direct ComfyUI renders (NOT H3 candidates; nothing enters H3's DB) of the #79 api_prompt with ONE condition changed.
Resumable: results.jsonl gets one line per finished (cond, seed); a rerun skips what is done. Test flag armed; outputs
/mnt/c/ai_tools/comfyui/output/h3_2_exp/h3_2_<cond>_*.mp4. Scoring = h3-dialogue-qc --file (CPU, cpu_threads=8) in a side thread.
usage: h3_2_lab.py <seed_set: s8|hold8|ep6|ep1> <cond> [<cond> ...]"""
import copy, json, os, queue, re, subprocess, sys, threading, time, urllib.request, uuid
sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag
H = "/mnt/c/ai_projects/workstation_ops/h3_2"
RES = f"{H}/evidence/results.jsonl"
API, COMFY = "http://127.0.0.1:8000/api/v1", "http://127.0.0.1:8188"
OUT = "/mnt/c/ai_tools/comfyui/output"
CG = "/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/ai-comfyui.service/memory.events"
SEEDS = json.load(open(f"{H}/seeds.json"))
LINE = "I finally saw it myself."
get = lambda u: json.load(urllib.request.urlopen(u, timeout=60))


def post(u, b):
    r = urllib.request.Request(u, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=120))


def base_ap():
    return json.load(open(f"{H}/evidence/api_prompt_79.json"))


def text_node(ap):
    return next(n for n in ap.values() if n["class_type"] == "PrimitiveStringMultiline")


# ---- conditions: each returns a modified api_prompt (one change) --------------------------------------------------
def c0(ap): return ap


def c1(ap):   # minimal prompt: subject definitions + 1 dialogue line + "quiet afterwards"
    text_node(ap)["inputs"]["value"] = (
        "subject_definitions:\n<Subject 1> is luca from <Picture 1>. <Audio 1> is the voice-timbre reference for <Subject 1> (S1).\n"
        "<Subject 2> is alberto from <Picture 2>.\n\ndetailed_description:\n"
        f"<Subject 1> (S1) <Audio 1> says: <d>[English] {LINE}</d>. Afterwards everything is silent.")
    return ap


def c1m(ap):  # truly minimal: subject definitions + the single dialogue line, NO trailing narration (C1 proved trailing prose is spoken aloud)
    text_node(ap)["inputs"]["value"] = (
        "subject_definitions:\n<Subject 1> is luca from <Picture 1>. <Audio 1> is the voice-timbre reference for <Subject 1> (S1).\n"
        "<Subject 2> is alberto from <Picture 2>.\n\ndetailed_description:\n"
        f"<Subject 1> (S1) <Audio 1> says: <d>[English] {LINE}</d>.")
    return ap


def c2(ap):   # short, calm 2.7 s reference audio (flat file in ComfyUI input; subfolders are not accepted by LoadAudio)
    ap["184"]["inputs"]["audio"] = "h3_2_ref_short.wav"
    return ap


def c3(ap):   # no reference audio at all (prompt loses every <Audio 1>/(S1) mention)
    t = text_node(ap); v = t["inputs"]["value"]
    v = v.replace(" <Audio 1> is the voice-timbre reference for <Subject 1> (S1).", "")
    v = re.sub(r"\n<Audio 1>: reference - [^\n]*", "", v)
    v = v.replace("<Subject 1> (S1) <Audio 1> says:", "<Subject 1> says:")
    assert "<Audio" not in v and "(S1)" not in v, v
    t["inputs"]["value"] = v
    del ap["136"]["inputs"]["ref_audios.ref_audio_0"]; del ap["184"]
    return ap


def c4(ap):   # clip length 5.17 s -> 3.04 s (73 frames = 17*4+5; PrimitiveFloat 2.6 -> round(62.4)=62 -> padded to 73); timeline re-timed
    ap["132"]["inputs"]["value"] = 2.6
    t = text_node(ap); v = t["inputs"]["value"]
    a = v.index("Execution timeline:\n"); b = v.index("\n\noverall_soundscape:")
    lines = v[a:b].split("\n")
    est, lead, spk, hold = lines[1], lines[2], lines[3], lines[4]
    rt = lambda s, x, y: re.sub(r"^\d+\.\d+s-\d+\.\d+s", f"{x}-{y}", s)
    new = "\n".join([lines[0], rt(est, "0.00s", "0.20s"), rt(lead, "0.20s", "0.60s"), rt(spk, "0.60s", "2.24s"), rt(hold, "2.24s", "3.04s")])
    t["inputs"]["value"] = v[:a] + new + v[b:]
    return ap


def c5(ap):   # audio flow shift 3.0 -> 6.0 (MiniMaxH3SigmaShift; video shift stays 12.0, the model default)
    ap["300"] = {"class_type": "MiniMaxH3SigmaShift", "inputs": {"model": ["141", 0], "shift_video": 12.0, "shift_audio": 6.0}}
    ap["126"]["inputs"]["model"] = ["300", 0]
    return ap


def c6(ap):   # official-style compact detailed_description (blueprint-like [Xs-Ys] timeline, no planner prose, no director guidance)
    t = text_node(ap); v = t["inputs"]["value"]
    a = v.index("detailed_description:\n"); b = v.index("\n\noverall_soundscape:")
    new = ("detailed_description:\n[Shot 1] Medium two-shot at the harbor rail. Luca turns his head slightly toward Alberto and speaks one short line; "
           "Alberto listens attentively with his mouth closed. The camera holds a steady static shot.\n\nTimeline:\n"
           f"[0s-0.2s] Both characters are still, lips closed.\n[0.2s-1.8s] <Subject 1> (S1) <Audio 1> says: <d>[English] {LINE}</d>.\n"
           "[1.8s-5.17s] Luca finishes speaking and his mouth closes; both remain quietly at the rail. Only <Subject 1> articulates speech; "
           "<Subject 2> remains silent with lips fully closed. NO additional intelligible dialogue occurs.")
    t["inputs"]["value"] = v[:a] + new + v[b:]
    return ap


def _ep1_base():
    return json.load(open(f"{H}/evidence/detail_EP1.json"))["workflow_snapshot"]["api_prompt"]


def c8(ap):   # CONTINUE workflow (22-frame video+audio context from a previous clip) with the EP7 line; window widened to fit the line
    ap = _ep1_base(); t = text_node(ap); v = t["inputs"]["value"]
    v = v.replace("It was huge!", LINE).replace("0.20s-1.40s", "0.20s-2.30s").replace("1.40s-4.25s", "2.30s-4.25s")
    t["inputs"]["value"] = v
    return ap


def c9(ap):   # same CONTINUE workflow, original EP1 line ("It was huge!"): baseline of the context workflow on the new seeds
    return _ep1_base()


COND = {"C0": c0, "C1": c1, "C2": c2, "C3": c3, "C4": c4, "C5": c5, "C1m": c1m, "C6": c6, "C8": c8, "C9": c9}
if os.path.exists(f"{H}/scripts/c7.py"):
    exec(open(f"{H}/scripts/c7.py").read())          # defines c7 (+ COND["C7"]) once the effective factors are known


def finish(ap, cond, idx, seed):
    ap = copy.deepcopy(ap)
    for k in [k for k, n in ap.items() if n["class_type"] == "MiniMaxH3MotionContextSaveLatent"]: del ap[k]   # no H3 motion-context latent file written
    for n in ap.values():
        if n["class_type"] == "RandomNoise": n["inputs"]["noise_seed"] = seed
        if n["class_type"] == "SaveVideo": n["inputs"]["filename_prefix"] = f"h3_2_exp/h3_2_{cond}_s{idx}_{str(seed)[-4:]}"
    return ap


def checks():
    ev = {}
    try:
        ev = dict(l.split() for l in open(CG).read().splitlines())
    except OSError:
        pass
    mem = next(int(l.split()[1]) for l in open("/proc/meminfo") if l.startswith("MemAvailable")) // 1024 // 1024
    return {"oom": int(ev.get("oom", -1)), "oom_kill": int(ev.get("oom_kill", -1)), "mem_available_gib": mem,
            "health": get(f"{API}/health").get("status")}


def done_set():
    s = set()
    if os.path.exists(RES):
        for l in open(RES):
            r = json.loads(l)
            if r.get("type") == "render" and "verdict" in r: s.add((r["cond"], r["seed"], r.get("set")))
    return s


def score(q, lock):
    while True:
        item = q.get()
        if item is None: return
        rec = item
        p = subprocess.run(["/home/justin/.local/bin/h3-dialogue-qc", "--file", f"{OUT}/{rec['video']}", "--expected", rec["expected"], "--json"], capture_output=True, text=True)
        try:
            r = json.loads(p.stdout); rec.update(verdict=r["verdict"], cer=r["cer"], extra_chars=r["extra_chars"], asr=r["asr"], speech_start_s=r["speech_start_s"], speech_end_s=r["speech_end_s"])
        except Exception:
            rec["qc_error"] = (p.stdout + p.stderr)[-300:]
        with lock:
            open(RES, "a").write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(time.strftime("%H:%M:%S"), rec["cond"], rec["seed"], rec.get("verdict"), rec.get("cer"), rec.get("extra_chars"), flush=True)


def render(ap, set_name, cond, idx, seed, expected):
    t0 = time.time()
    pid = post(f"{COMFY}/prompt", {"prompt": ap, "client_id": str(uuid.uuid4())})["prompt_id"]
    while True:
        h = get(f"{COMFY}/history/{pid}")
        if pid in h and h[pid].get("status", {}).get("completed") is not None: break
        time.sleep(3)
    h = h[pid]
    files = [f"{i['subfolder']}/{i['filename']}" for o in h["outputs"].values() for k in ("images", "videos") for i in o.get(k, []) if str(i["filename"]).endswith(".mp4")]
    return {"type": "render", "set": set_name, "cond": cond, "idx": idx, "seed": seed, "ok": h["status"].get("status_str") == "success", "video": files[0] if files else None,
            "wall_s": round(time.time() - t0, 1), "expected": expected, "prompt_sha": __import__("hashlib").sha256(text_node(ap)["inputs"]["value"].encode()).hexdigest()[:12]}


def main():
    set_name, conds = sys.argv[1], sys.argv[2:]
    seeds = SEEDS[set_name]
    base = SETS_BASE.get(set_name, base_ap)() if "SETS_BASE" in globals() else base_ap()
    expected = EXPECTED.get(set_name, LINE) if "EXPECTED" in globals() else LINE
    q, lock = queue.Queue(), threading.Lock()
    th = threading.Thread(target=score, args=(q, lock)); th.start()
    done = done_set()
    for cond in conds:
        c = checks(); c.update(type="check", before=f"{cond}/{set_name}", t=time.strftime("%H:%M:%S"))
        with lock: open(RES, "a").write(json.dumps(c) + "\n")
        print("CHECK", c, flush=True)
        if c["health"] != "ok" or c["oom"] > 0 or c["mem_available_gib"] < 6:
            print("ABORT: unhealthy", c); break
        for idx, seed in enumerate(seeds, 1):
            if (cond, seed, set_name) in done: continue
            h3_test_flag.arm(60, note=f"h3_2 {cond}")
            ap = finish(COND[cond](copy.deepcopy(base)), cond, idx, seed)
            try:
                rec = render(ap, set_name, cond, idx, seed, expected)
            except Exception as e:                               # e.g. HTTP 400 validation error: record it, keep going
                detail = e.read().decode()[:400] if hasattr(e, "read") else ""
                rec = {"type": "render", "set": set_name, "cond": cond, "idx": idx, "seed": seed, "ok": False, "video": None, "error": f"{type(e).__name__}: {e} {detail}"}
                print("ERROR", rec["error"], flush=True)
            if rec["video"]: q.put(rec)
            else:
                with lock: open(RES, "a").write(json.dumps(rec) + "\n")
    q.put(None); th.join()
    c = checks(); c.update(type="check", after=",".join(conds), t=time.strftime("%H:%M:%S"))
    open(RES, "a").write(json.dumps(c) + "\n"); print("CHECK", c)
    h3_test_flag.disarm(10)


if __name__ == "__main__":
    main()
