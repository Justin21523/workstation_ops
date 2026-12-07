"""H3-0 B4: small A/B renders straight through ComfyUI (agent_work experiment, NOT H3 candidates: nothing enters H3's DB, nothing can become canonical).
Takes the exact api_prompt H3 submitted for a base candidate, changes only the prompt text (variant), and renders into ComfyUI output/h3_0_ab/.
usage: ab_render.py <base_candidate_id> <variant_name> [seed]"""
import json, re, sys, time, urllib.request, uuid
sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag
API, COMFY = "http://127.0.0.1:8000/api/v1", "http://127.0.0.1:8188"
NEG = " NO additional intelligible dialogue occurs."


def v_base(t): return t
def v_noneg(t):            # drop the closing "NO additional intelligible dialogue occurs." clause
    assert NEG in t; return t.replace(NEG, "")
def v_plain(t):            # no <d> tag / language tag / delivery hint: plain quoted speech
    t = re.sub(r"\(delivery: [^)]*\)\s*", "", t)
    return re.sub(r"says: <d>\[English\] (.*?)</d>\.", r'says: "\1"', t)
def v_short(t):            # dialogue shortened by about half
    return t.replace("I finally saw it myself.", "I saw it.")
def v_noneg_wide(t):       # noneg + the spoken window widened so the line is not squeezed (slower delivery)
    t = v_noneg(t)
    t = t.replace("0.20s-1.56s: Continued physical lead-in", "0.20s-0.80s: Continued physical lead-in")
    t = t.replace("1.56s-3.20s: (delivery: speaking this single line quickly and urgently, then stopping at once)", "0.80s-3.60s: (delivery: speaking calmly at a natural pace)")
    return t.replace("3.20s-5.17s: Speaker finishes", "3.60s-5.17s: Speaker finishes")
def v_nolead(t):          # drop the long "continued physical lead-in" line: the line starts right after the 0.2 s silent head, like approved clips
    m = re.search(r"0\.20s-1\.56s: Continued physical lead-in[^\n]*\n", t); assert m
    t = t.replace(m.group(0), "")
    assert "1.56s-3.20s: (delivery" in t
    return t.replace("1.56s-3.20s: (delivery", "0.20s-1.84s: (delivery").replace("3.20s-5.17s: Speaker finishes", "1.84s-5.17s: Speaker finishes")
VARIANTS = {"nolead": v_nolead, "base": v_base, "noneg": v_noneg, "plain": v_plain, "short": v_short, "noneg_wide": v_noneg_wide}


def get(url): return json.load(urllib.request.urlopen(url, timeout=60))
def post(url, body): return json.load(urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}), timeout=60))


def main():
    cid, name = sys.argv[1], sys.argv[2]
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else None
    cid = f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}" if "-" not in cid else cid
    d = get(f"{API}/review/candidates/{cid}/detail")
    ap = json.loads(json.dumps(d["workflow_snapshot"]["api_prompt"]))
    for nid, n in ap.items():
        if n["class_type"] == "PrimitiveStringMultiline":
            n["inputs"]["value"] = VARIANTS[name](n["inputs"]["value"])
        if n["class_type"] == "RandomNoise" and seed:
            n["inputs"]["noise_seed"] = seed
        if n["class_type"] == "SaveVideo":
            n["inputs"]["filename_prefix"] = f"h3_0_ab/{name}_{int(time.time())}"
        if n["class_type"] == "MiniMaxH3MotionContextSaveLatent":
            n["inputs"]["filename_prefix"] = f"h3_0_ab/latent_{name}_{int(time.time())}"
    h3_test_flag.arm(30, note=f"h3_0 ab {name}")
    t0 = time.time()
    pid = post(f"{COMFY}/prompt", {"prompt": ap, "client_id": str(uuid.uuid4())})["prompt_id"]
    while True:
        h = get(f"{COMFY}/history/{pid}")
        if pid in h and h[pid].get("status", {}).get("completed") is not None:
            break
        time.sleep(3)
    h = h[pid]; ok = h["status"].get("status_str") == "success"
    files = [f"{i['subfolder']}/{i['filename']}" for o in h["outputs"].values() for k in ("images", "videos") for i in o.get(k, []) if str(i["filename"]).endswith(".mp4")]
    print(json.dumps({"variant": name, "ok": ok, "seed": [n['inputs'].get('noise_seed') for n in ap.values() if n['class_type'] == 'RandomNoise'][0], "wall_s": round(time.time() - t0, 1), "video": files}))
    h3_test_flag.disarm(10)


if __name__ == "__main__":
    main()
