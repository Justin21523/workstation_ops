"""H3-1 fallback verification (NOT the official H3 path): straight ComfyUI render of a base candidate's exact api_prompt where ONLY the
'Execution timeline' block is replaced by the one the patched compiler (overlay) produces. Nothing enters H3's DB (cannot become canonical),
test flag armed, output in ComfyUI output/h3_1_direct/. Scored afterwards with h3-dialogue-qc-equivalent code.
usage: h3_1_direct.py <base_candidate_id(32hex)> <golden_label> <seed> <tag>"""
import json, re, sys, time, urllib.request, uuid
sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag
API, COMFY = "http://127.0.0.1:8000/api/v1", "http://127.0.0.1:8188"
cid, label, seed, tag = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
dash = f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}"
get = lambda u: json.load(urllib.request.urlopen(u, timeout=60))
def post(u, b):
    r = urllib.request.Request(u, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}); return json.load(urllib.request.urlopen(r, timeout=120))
import os
new_text = json.load(open("/mnt/c/ai_projects/workstation_ops/h3_1/evidence/golden_after.json"))[label]["text"]
if os.environ.get("DELIVERY"):
    new_text = new_text.replace("(delivery: brisk, urgent pace)", f"(delivery: {os.environ['DELIVERY']})")
blk = lambda t: re.search(r"Execution timeline:\n.*?(?=\n\noverall_soundscape:)", t, re.S)
d = get(f"{API}/review/candidates/{dash}/detail")
ap = json.loads(json.dumps(d["workflow_snapshot"]["api_prompt"]))
for n in ap.values():
    if n["class_type"] == "PrimitiveStringMultiline":
        old = n["inputs"]["value"]; m = blk(old); assert m and blk(new_text)
        n["inputs"]["value"] = old.replace(m.group(0), blk(new_text).group(0))
        prompt_used = n["inputs"]["value"]
    if n["class_type"] == "RandomNoise": n["inputs"]["noise_seed"] = seed
    if n["class_type"] == "SaveVideo": n["inputs"]["filename_prefix"] = f"h3_1_direct/{tag}_{seed}"
    if n["class_type"] == "MiniMaxH3MotionContextSaveLatent": n["inputs"]["filename_prefix"] = f"h3_1_direct/latent_{tag}_{seed}"
h3_test_flag.arm(30, note=f"h3_1 direct {tag}")
t0 = time.time(); pid = post(f"{COMFY}/prompt", {"prompt": ap, "client_id": str(uuid.uuid4())})["prompt_id"]
while True:
    h = get(f"{COMFY}/history/{pid}")
    if pid in h and h[pid].get("status", {}).get("completed") is not None: break
    time.sleep(3)
h = h[pid]; ok = h["status"].get("status_str") == "success"
files = [f"{i['subfolder']}/{i['filename']}" for o in h["outputs"].values() for k in ("images", "videos") for i in o.get(k, []) if str(i["filename"]).endswith(".mp4")]
print(json.dumps({"tag": tag, "label": label, "base": cid, "ok": ok, "seed": seed, "wall_s": round(time.time() - t0, 1), "video": files, "timeline": blk(prompt_used).group(0)}, ensure_ascii=False))
