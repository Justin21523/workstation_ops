#!/mnt/c/ai_tools/speaker_embed/venv/bin/python
"""M14-5 step 2A (CPU only): voiceprint every h3_reference audio chunk against the voice-intake roster (project 06e7950c), margin_threshold from roster.json.
Output JSON: per chunk similarity to each character centroid, closest, margin, verdict.  Same method as vi_qc.score_audio (au.emb + centroids)."""
import os, sys, json, numpy as np
os.environ["CUDA_VISIBLE_DEVICES"] = ""; os.environ["OMP_NUM_THREADS"] = "4"
import torch; torch.set_num_threads(4)
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import vi_audio as au
ROSTER = "/mnt/c/ai_tools/voice_intake/data/06e7950c-0690-4853-9da3-74474b101ff0/roster.json"
MIN_SEC = float(os.environ.get("SPK_MIN_SEC", "1.3"))          # same minimum as vi_qc.MIN_TURN_SEC: shorter spans are not voiceprinted ("human_review")
chunks = json.load(open(sys.argv[1])); out = sys.argv[2]
r = json.load(open(ROSTER)); thr = float(r["margin_threshold"])
cent = {n: np.asarray(np.load(c["file"], allow_pickle=True)["centroid"], dtype=np.float32) for n, c in r["centroids"].items()}
res = {}; cache = {}
for c in chunks:
    v = c["file_path"]
    if v not in cache: cache[v] = au.load(v)
    a = cache[v]; s, e = c["timestamp_start"], c["timestamp_end"]; sec = e - s
    item = {"seconds": round(sec, 2)}
    if sec < MIN_SEC:
        item["verdict"] = "too_short"
    else:
        x = a[int(max(s - 0.05, 0) * au.SR): int((e + 0.05) * au.SR)]
        em = au.emb(x); sims = {n: float(em @ cv) for n, cv in cent.items()}
        top = sorted(sims, key=sims.get, reverse=True); margin = sims[top[0]] - sims[top[1]]
        item.update(similarity={n: round(v, 3) for n, v in sims.items()}, closest=top[0], margin=round(margin, 3), verdict="confident" if margin >= thr else "low_margin")
    res[c["chunk_id"]] = item
json.dump({"margin_threshold": thr, "min_seconds": MIN_SEC, "roster": ROSTER, "results": res}, open(out, "w"), indent=1)
import collections; print(collections.Counter(x["verdict"] for x in res.values()))
