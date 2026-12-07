"""Section 1 visual metrics (CPU): identity of the on-screen characters against their reference pictures, CLIP similarity of the
two frames either side of the join, and a contact sheet. Writes evidence/consistency.json and sheets/joins.png."""
import json, os, subprocess, sys, tempfile
os.environ["CUDA_VISIBLE_DEVICES"] = ""
import importlib.machinery, importlib.util
loader = importlib.machinery.SourceFileLoader("spk", "/mnt/c/ai_tools/agent/h3-speaker-qc")
spk = importlib.util.module_from_spec(importlib.util.spec_from_loader("spk", loader)); loader.exec_module(spk)
from PIL import Image, ImageDraw
W = "/mnt/c/ai_projects/workstation_ops/h3_3b4"
PROJECT = "06e7950c-0690-4853-9da3-74474b101ff0"
rows = {r["label"]: r for r in map(json.loads, open(f"{W}/evidence/renders_s1.jsonl"))}
detector = spk.landmarker()
identity = spk.Identity(spk.pictures_of(PROJECT), detector)


def frame(video, t):
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        where = ["-sseof", str(t)] if t < 0 else ["-ss", str(t)]
        subprocess.run(["ffmpeg", "-y", "-v", "error", *where, "-i", video, "-frames:v", "1", f.name], check=True)
        return Image.open(f.name).convert("RGB")


def video(label):
    return f"{W}/videos/{label}_try{rows[label]['rerolls']}.mp4"


def edge_frame(label, side):
    f = rows[label]["final"]
    if side == "end":
        return frame(video(label), round(min(f["speech_out"] + 0.17, float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video(label)])) - 0.1), 3))
    return frame(video(label), round(max(f["speech_in"] - 0.08, 0.0), 3))


def ident(label):
    """Similarity of each visible, expected speaker's crop to its own reference, plus whether it is the closest reference."""
    speaker = rows[label]["lines"][0][0]
    f = rows[label]["final"]
    mid = (f["speech_in"] + f["speech_out"]) / 2
    images = [frame(video(label), round(t, 3)) for t in (f["speech_in"], mid, f["speech_out"])]
    best = None
    for image in images:
        for box, _ in spk.faces(detector, image):
            score = identity.score([spk.upper_body(image, box)])
            if best is None or score[speaker] - max(v for k, v in score.items() if k != speaker) > best[0]:
                best = (score[speaker] - max(v for k, v in score.items() if k != speaker), score[speaker])
    return best and {"margin": round(best[0], 3), "similarity": round(best[1], 3)}


def clip_sim(a, b):
    return round(float(identity.embed(a) @ identity.embed(b)), 3)


out, strips = {}, []
for label, r in rows.items():
    if not label.endswith(("_X1", "_X2")):
        continue
    stem, scheme = label.rsplit("_", 1)
    key, n = stem.rsplit("_", 1)
    # the Clip before: the shared first Clip, or the approved X2 Clip of the chain; for X1 in D1 the previous X1 Clip
    previous = f"{key}_1" if n == "2" else f"{key}_{int(n) - 1}_{scheme}"
    a, b = edge_frame(previous, "end"), edge_frame(label, "start")
    out[label] = {"previous": previous, "scene_similarity": clip_sim(a, b), "identity": ident(label), "identity_previous": ident(previous)}
    print(label, out[label], flush=True)
    strip = Image.new("RGB", (960, 292), "white")
    strip.paste(a.resize((480, 272)), (0, 20)); strip.paste(b.resize((480, 272)), (480, 20))
    ImageDraw.Draw(strip).text((6, 4), f"{label}  left: end of {previous}   right: start of {label}   scene sim {out[label]['scene_similarity']}", fill="black")
    strips.append((label, strip))
json.dump(out, open(f"{W}/evidence/consistency.json", "w"), indent=1)
os.makedirs(f"{W}/sheets", exist_ok=True)
for scheme in ("X1", "X2"):
    chosen = [s for l, s in sorted(strips) if l.endswith(scheme)]
    sheet = Image.new("RGB", (1920, 292 * ((len(chosen) + 1) // 2)), "white")
    for i, s in enumerate(chosen):
        sheet.paste(s, (960 * (i % 2), 292 * (i // 2)))
    sheet.save(f"{W}/sheets/joins_{scheme}.png")
