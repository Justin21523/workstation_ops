#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""Spectrogram (0-5 kHz, 80 dB range) + ECAPA self/other curve for one original reference."""
import json, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw
W = "/mnt/c/ai_projects/workstation_ops/h3_3b2"
R = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/references/7b449f8a-132d-4190-b61a-2ebae5a1c39b"
pur = json.load(open(f"{W}/evidence/purity.json"))
for k in ("luca", "alberto"):
    a = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", f"{R}/{k}_aud.v1.mp4", "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout, np.int16).astype(np.float32) / 32768
    n, hop = 1024, 160
    S = np.array([np.abs(np.fft.rfft(a[i:i + n] * np.hanning(n)))[:320] for i in range(0, len(a) - n, hop)]).T
    db = 20 * np.log10(S + 1e-6); db = np.clip((db - (db.max() - 80)) / 80, 0, 1)
    sec = len(a) / 16000; width = int(sec * 100)
    spec = Image.fromarray((db[::-1] * 255).astype(np.uint8)).resize((width, 360))
    out = Image.new("RGB", (width, 540), "white"); out.paste(spec.convert("RGB"), (0, 20))
    d = ImageDraw.Draw(out)
    d.text((4, 4), f"{k}: spectrogram 0-5 kHz | below: ECAPA 1s window self(blue) other(red), y 0..0.7", fill="black")
    for t in range(int(sec) + 1):
        d.line([(t * 100, 380), (t * 100, 386)], fill="black"); d.text((t * 100 + 2, 386), str(t), fill="black")
    y = lambda v: 535 - v / 0.7 * 135
    for field, color in (("self", "blue"), ("other", "red")):
        pts = [((w["t"] + 0.5) * 100, y(w[field])) for w in pur[k]["windows"]]
        for p, q in zip(pts, pts[1:]):
            if q[0] - p[0] <= 30: d.line([p, q], fill=color, width=2)
        for p in pts: d.ellipse([p[0] - 2, p[1] - 2, p[0] + 2, p[1] + 2], fill=color)
    out.save(f"{W}/sheets/purity_{k}.png")
    print(k, out.size)
