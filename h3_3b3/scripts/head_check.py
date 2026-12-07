"""Section 1: every context Clip of H3-3b2 -- ASR plain vs padded with 1 s silence, onset level, 1.5 s head files. CPU."""
import json, re, shutil, sys
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import numpy as np, soundfile as sf
import vi_audio as au
W, P = "/mnt/c/ai_projects/workstation_ops/h3_3b3", "/mnt/c/ai_projects/workstation_ops/h3_3b2"
state = json.load(open(P + "/evidence/state.json"))
role = {x["clip_id"]: x["workflow_role"] for v in state.values() if isinstance(v, dict) for x in v.get("segments", [])}
norm = lambda s: re.sub(r"[^a-z0-9' ]", " ", s.lower()).split()
out = []
for line in open(P + "/evidence/renders.jsonl"):
    r = json.loads(line)
    ro = role.get(r["clip_id"])
    if ro not in ("CONTINUE", "SPEAKER_FIX") or not r["lines"]:
        continue
    name = f"{r['label']}_try{r['rerolls']}"
    a = au.load(f"{P}/videos/{name}.mp4")
    script = norm(" ".join(x[1] for x in r["lines"]))
    text = lambda x: norm(" ".join(w["word"] for w in au.words(x)))
    plain, padded = text(a), text(np.concatenate([np.zeros(16000, np.float32), a]))
    db = au.frame_db(a)
    ref = float(np.percentile(db, 90))
    onset = next((i * 0.02 for i, v in enumerate(db) if v > ref - 20), None)
    missing = lambda got: 0 if got[:2] == script[:2] else next((k for k in range(len(script)) if got[:1] == script[k:k + 1]), len(script))
    item = {"name": name, "role": ro, "script_head": script[:4], "plain_head": plain[:4], "padded_head": padded[:4],
            "head_missing_plain": missing(plain), "head_missing_padded": missing(padded), "onset_s": onset,
            "level_first_100ms_rel_db": round(float(db[:5].max() - ref), 1), "seconds": round(len(a) / 16000, 2)}
    out.append(item)
    sf.write(f"{W}/listen/head_{name}.wav", a[:24000], 16000)
    print(name, ro, item["head_missing_plain"], item["head_missing_padded"], onset, item["level_first_100ms_rel_db"], plain[:3], padded[:3], flush=True)
json.dump(out, open(W + "/evidence/head_check.json", "w"), indent=1)
