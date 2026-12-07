"""Section 3 validation: re-score every H3-3b2 Clip with the stricter text QC (CPU)."""
import json, sys
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import numpy as np
import vi_qc
P, W = "/mnt/c/ai_projects/workstation_ops/h3_3b2", "/mnt/c/ai_projects/workstation_ops/h3_3b3"
cent = {c: np.load(f"/mnt/c/ai_tools/voice_intake/data/06e7950c-0690-4853-9da3-74474b101ff0/{c}/current/qc_centroid.npz")["centroid"] for c in ("luca", "alberto")}
keys = {"s1": "luca", "s2": "alberto"}
out = {}
for line in open(P + "/evidence/renders.jsonl"):
    r = json.loads(line)
    name = f"{r['label']}_try{r['rerolls']}"
    turns = [{"speaker_key": k, "text": t} for k, t in r["lines"]]
    res = vi_qc.score_audio(f"{P}/videos/{name}.mp4", turns, cent, 0.186, keys, r["group"] == "D7")
    out[name] = {k: res.get(k) for k in ("text_verdict", "head_missing", "tail_missing", "words_complete", "asr", "asr_raw", "speech_in", "speech_out")}
    if res["text_verdict"] != "PASS":
        print(name, res["text_verdict"], res.get("head_missing"), res.get("tail_missing"), repr(res["asr"]), flush=True)
json.dump(out, open(W + "/evidence/rescore_text.json", "w"), indent=1)
print("clips", len(out), "PASS", sum(v["text_verdict"] == "PASS" for v in out.values()))
