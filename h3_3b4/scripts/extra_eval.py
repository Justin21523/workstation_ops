"""Section 2: FAIL_EXTRA_SPEECH on every stored H3-3b2 and H3-3b3 Clip (CPU)."""
import json, sys, glob
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import numpy as np
import vi_qc
OPS = "/mnt/c/ai_projects/workstation_ops"
cent = {c: np.load(f"/mnt/c/ai_tools/voice_intake/data/06e7950c-0690-4853-9da3-74474b101ff0/{c}/current/qc_centroid.npz")["centroid"] for c in ("luca", "alberto")}
keys = {"s1": "luca", "s2": "alberto"}
out = {}
for src, files in (("b2", ["h3_3b2/evidence/renders.jsonl"]), ("b3", ["h3_3b3/evidence/renders_reg.jsonl", "h3_3b3/evidence/renders_cmp.jsonl"])):
    for f in files:
        for line in open(f"{OPS}/{f}"):
            r = json.loads(line)
            name = f"{r['label']}_try{r['rerolls']}"
            video = f"{OPS}/h3_3{src}/videos/{name}.mp4"
            turns = [{"speaker_key": k, "text": t} for k, t in r["lines"]]
            events = ["Luca laughs warmly after the line"] if r["group"] == "D7" else []
            res = vi_qc.score_audio(video, turns, cent, 0.186, keys, bool(events), events)
            out[f"{src}/{name}"] = {k: res.get(k) for k in ("text_verdict", "extra_speech", "asr", "asr_raw", "vad", "speech_in", "speech_out", "extra_chars")}
            if res["text_verdict"] != "PASS":
                print(src, name, res["text_verdict"], res.get("extra_speech"), repr(res["asr"][:90]), flush=True)
json.dump(out, open(f"{OPS}/h3_3b4/evidence/extra_eval.json", "w"), indent=1)
print("clips", len(out), "extra", sum(bool((v["extra_speech"] or {}).get("extra")) for v in out.values()))
