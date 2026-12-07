"""A2: candidate voice cards (new files, originals only read) and their metrics. CPU only."""
import hashlib, json, pathlib, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from ecapa import *
W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b2")
R = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/references/7b449f8a-132d-4190-b61a-2ebae5a1c39b"
CANDS = {"luca": [("L1", 1.92, 6.45, "I've never seen this much pasta in one place, not even at the festival. Alberto always says I eat too slow."),
                  ("L2", 8.86, 12.88, "Okay, maybe not that fast, but it's worth the wait. You have to try some."),
                  ("L3", 0.00, 4.70, "Mamma mia, it's, it's magnificent. I've never seen this much pasta in one place, not even at the festival.")],
         "alberto": [("A1", 0.40, 4.40, "You really think so? I mean, I tried my best."),
                     ("A2", 4.85, 9.95, "Wait, if I can do that, then I can definitely build the Vespa!"),
                     ("A3", 10.75, 14.80, "Silencio Bruno! We're going to the moon, Luca!")]}
pauses = json.loads((W / "evidence/pauses.json").read_text())
audio = {k: load(f"{R}/{k}_aud.v1.mp4") for k in CANDS}


def windows(a, hop=0.25):
    mask = speech_mask(a)
    return [(float(s), emb(a[int(s * SR): int((s + 1) * SR)])) for s in np.arange(0, len(a) / SR - 1 + 1e-6, hop)
            if mask[int(s / 0.02): int((s + 1) / 0.02)].mean() >= 0.5]


full = {k: windows(a) for k, a in audio.items()}
out = {}
for name, cands in CANDS.items():
    other = "alberto" if name == "luca" else "luca"
    other_c = unit(np.mean([e for _, e in full[other]], 0))
    for cid, s, e, text in cands:
        path = W / f"voice_cards/{name}_{cid}.wav"
        if not path.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-n", "-ss", str(s), "-t", str(round(e - s, 3)), "-i", f"{R}/{name}_aud.v1.mp4",
                            "-vn", "-ar", "32000", "-c:a", "pcm_s16le", str(path)], check=True)
        a = load(path); card_e = emb(a); w = windows(a)
        selfc = [float(x @ unit(np.mean([y for t2, y in w if abs(t2 - t) >= 1.0], 0))) for t, x in w if any(abs(t2 - t) >= 1.0 for t2, _ in w)]
        rest = unit(np.mean([y for t, y in full[name] if t + 1 <= s or t >= e], 0))  # original WITHOUT the card's own span
        db, mask = frame_db(a), speech_mask(a)
        inside = [p for p in pauses[name] if p["start"] < e and p["end"] > s]
        out[cid] = {"character": name, "start": s, "end": e, "seconds": round(len(a) / SR, 2), "text": text,
                    "self_consistency": round(float(np.mean(selfc)), 3), "sim_to_rest_of_original": round(float(card_e @ rest), 3),
                    "sim_to_other_character": round(float(card_e @ other_c), 3), "margin": round(float(card_e @ rest - card_e @ other_c), 3),
                    "pitch_median_hz": f0_semitones(a)[0], "pitch_std_semitones": f0_semitones(a)[1],
                    "loudness_std_db": round(float(db[mask].std()), 2), "speech_db": round(float(np.median(db[mask])), 1),
                    "pause_db": round(float(np.median([p["rms_db"] for p in inside])), 1) if inside else None,
                    "tonal_peaks_in_pauses": sum(p["tonal_peak_count"] for p in inside), "pauses_checked": len(inside),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "file": str(path)}
(W / "evidence/cards.json").write_text(json.dumps(out, indent=1))
for k, v in out.items():
    print(k, {x: v[x] for x in v if x not in ("text", "sha256", "file", "character")})
