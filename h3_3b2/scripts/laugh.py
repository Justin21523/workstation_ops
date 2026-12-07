"""D7: what is in the audio after the scripted line ends? (energy, VAD, voiceprint, pitch). CPU only."""
import json, sys
sys.path.insert(0, "/mnt/c/ai_tools/voice_intake")
import numpy as np
import vi_audio as au
import soundfile as sf
W = "/mnt/c/ai_projects/workstation_ops/h3_3b2"
rows = [json.loads(l) for l in open(f"{W}/evidence/renders.jsonl")]
state = json.load(open(f"{W}/evidence/state.json"))
P = "/mnt/c/ai_tools/voice_intake/data/06e7950c-0690-4853-9da3-74474b101ff0"
cent = {c: np.load(f"{P}/{c}/current/qc_centroid.npz")["centroid"] for c in ("luca", "alberto")}
out = {}
for r in (r for r in rows if r["group"] == "D7"):
    a = au.load(f"{W}/videos/{r['label']}_try{r['rerolls']}.mp4")
    end = r["final"]["turns"][0]["span"][1]
    db = au.frame_db(a)
    speech_db = np.median(db[: int(end / 0.02)])
    loud = [i * 0.02 for i in range(int((end + 0.1) / 0.02), len(db)) if db[i] > speech_db - 15]
    item = {"seconds": round(len(a) / 16000, 2), "line_end": end, "loud_after_line_s": round(len(loud) * 0.02, 2),
            "from": round(loud[0], 2) if loud else None, "to": round(loud[-1], 2) if loud else None,
            "trim_end": state[r["label"].rsplit("_", 1)[0]]["assembly"]["trims"][0]["end_sec"]}
    if loud and loud[-1] - loud[0] > 0.3:
        part = a[int(loud[0] * 16000): int((loud[-1] + 0.02) * 16000)]
        e = au.emb(part)
        item.update(similarity={k: round(float(e @ v), 2) for k, v in cent.items()}, pitch=au.delivery(part)["pitch_hz"],
                    asr="".join(w["word"] for w in au.words(part)).strip())
        sf.write(f"{W}/listen/{r['label']}_after_line.wav", part, 16000)
    out[r["label"]] = item
    print(r["label"], item)
json.dump(out, open(f"{W}/evidence/laugh.json", "w"), indent=1)
