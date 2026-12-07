#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""Exploratory mouth attribution: MediaPipe FaceLandmarker on every frame vs the ASR sentence windows. CPU only."""
import os
os.environ["CUDA_VISIBLE_DEVICES"] = ""
import json, subprocess, sys, tempfile, glob
import numpy as np, mediapipe as mp
from PIL import Image
from mediapipe.tasks.python import vision, BaseOptions
H = "/mnt/c/ai_projects/workstation_ops/h3_3b"
lm = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
    base_options=BaseOptions(model_asset_path="/mnt/c/ai_tools/vision_probe/models/face_landmarker.task", delegate=BaseOptions.Delegate.CPU),
    num_faces=2, min_face_detection_confidence=0.3, min_face_presence_confidence=0.3, running_mode=vision.RunningMode.IMAGE))
asr = json.load(open(f"{H}/evidence/asr.json"))
windows = {k: {"video": f"{H}/videos/{k}.mp4", "lines": [l for l in v["lines"] if "start" in l]} for k, v in asr.items() if k.startswith("D2_")}
out = json.load(open(f"{H}/evidence/mouth.json")) if os.path.exists(f"{H}/evidence/mouth.json") else {}
for key, w in windows.items():
    if key in out:
        continue
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["ffmpeg", "-v", "error", "-i", w["video"], f"{tmp}/%04d.png"], check=True)
        series = {"left": {}, "right": {}}; yellow = {"left": [], "right": []}; n = 0; counts = {0: 0, 1: 0, 2: 0}
        for n, f in enumerate(sorted(glob.glob(f"{tmp}/*.png"))):
            im = np.asarray(Image.open(f).convert("RGB")); hh, ww, _ = im.shape
            res = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(im)))
            counts[min(len(res.face_landmarks), 2)] += 1
            for face in res.face_landmarks:
                xs = [p.x for p in face]; ys = [p.y for p in face]
                side = "left" if np.mean(xs) < 0.5 else "right"
                height = abs(face[152].y - face[10].y) * hh
                series[side][n] = float(np.hypot((face[13].x - face[14].x) * ww, (face[13].y - face[14].y) * hh) / max(height, 1))
                if n % 8 == 0:   # shirt colour below the chin: yellow tank top identifies Alberto
                    y0, y1 = int(min(max(ys) + .05, .95) * hh), int(min(max(ys) + .3, 1) * hh)
                    crop = im[y0:y1, int(max(min(xs), 0) * ww):int(min(max(xs), 1) * ww)].astype(int)
                    if crop.size: yellow[side].append(float(((crop[..., 0] > 140) & (crop[..., 1] > 110) & (crop[..., 2] < 110) & (crop[..., 0] - crop[..., 2] > 70)).mean()))
        total = n + 1
        rec = {"frames": total, "faces_per_frame": counts, "yellow_below": {s: round(float(np.mean(v)), 3) if v else None for s, v in yellow.items()}, "lines": []}
        for line in w["lines"]:
            a, b = int(line["start"] * 24), int(np.ceil(line["end"] * 24)) + 1
            stat = {}
            for s in ("left", "right"):
                v = [series[s][i] for i in range(a, min(b, total)) if i in series[s]]
                stat[s] = {"coverage": round(len(v) / max(b - a, 1), 2), "motion": round(float(np.std(v)), 4) if len(v) >= 4 else None}
            rec["lines"].append({**line, **stat})
        out[key] = rec
        print(key, counts, rec["yellow_below"], [(l["speaker"], l["left"], l["right"]) for l in rec["lines"]], flush=True)
        json.dump(out, open(f"{H}/evidence/mouth.json", "w"), indent=1)
print("DONE", len(out))
