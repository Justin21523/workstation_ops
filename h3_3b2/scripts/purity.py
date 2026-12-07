"""A1: sliding 1 s window ECAPA self-consistency of each ORIGINAL reference (read-only), pauses and pitch."""
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from ecapa import *
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b2")
R = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/references/7b449f8a-132d-4190-b61a-2ebae5a1c39b"
audio = {k: load(f"{R}/{k}_aud.v1.mp4") for k in ("luca", "alberto")}
wins = {}
for k, a in audio.items():
    mask = speech_mask(a); out = []
    for s in np.arange(0, len(a) / SR - 1.0 + 1e-6, 0.25):
        part = mask[int(s / 0.02): int((s + 1) / 0.02)]
        if part.mean() >= 0.5:
            out.append((float(s), float(part.mean()), emb(a[int(s * SR): int((s + 1) * SR)])))
    wins[k] = out
cent = {k: unit(np.mean([w[2] for w in v], 0)) for k, v in wins.items()}
res = {}
for k, a in audio.items():
    other = "alberto" if k == "luca" else "luca"
    rows = []
    for s, ratio, e in wins[k]:
        rest = unit(np.mean([w[2] for w in wins[k] if abs(w[0] - s) >= 1.0], 0))  # exclude overlapping windows
        rows.append({"t": round(s, 2), "speech_ratio": round(ratio, 2), "self": round(float(e @ rest), 3), "other": round(float(e @ cent[other]), 3)})
    db, mask = frame_db(a), speech_mask(a)
    quiet = db[~mask]
    res[k] = {"seconds": round(len(a) / SR, 2), "windows": rows,
              "self_mean": round(float(np.mean([r["self"] for r in rows])), 3), "self_min": min(r["self"] for r in rows),
              "windows_closer_to_other": [r["t"] for r in rows if r["other"] > r["self"]],
              "speech_db_median": round(float(np.median(db[mask])), 1), "pause_db_median": round(float(np.median(quiet)), 1) if len(quiet) else None,
              "pause_db_p10": round(float(np.percentile(quiet, 10)), 1) if len(quiet) else None, "pause_fraction": round(float((~mask).mean()), 2),
              "peak": round(float(np.abs(a).max()), 3), "clipped_samples": int((np.abs(a) > 0.999).sum()), "f0": f0_semitones(a)}
res["between_centroids"] = round(float(cent["luca"] @ cent["alberto"]), 3)
(W / "evidence/purity.json").write_text(json.dumps(res, indent=1))
for k in audio:
    r = res[k]
    print(k, {x: r[x] for x in r if x != "windows"})
    print("  " + " ".join(f"{w['t']:.2f}:{w['self']:.2f}/{w['other']:.2f}" for w in r["windows"]))
print("between", res["between_centroids"])
