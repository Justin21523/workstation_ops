#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""Longest pauses of each original: level and persistent tonal peaks (music / hum indicator). Also a zoomed spectrogram."""
import json, subprocess
import numpy as np
from PIL import Image, ImageDraw
W = "/mnt/c/ai_projects/workstation_ops/h3_3b2"
R = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/references/7b449f8a-132d-4190-b61a-2ebae5a1c39b"
res = {}
for k in ("luca", "alberto"):
    a = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", f"{R}/{k}_aud.v1.mp4", "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout, np.int16).astype(np.float32) / 32768
    db = np.array([20 * np.log10(np.sqrt((a[i:i + 320] ** 2).mean()) + 1e-9) for i in range(0, len(a) - 320, 320)])
    quiet = db < -42
    runs, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]: j += 1
            if j - i >= 15: runs.append((i * 0.02 + 0.04, j * 0.02 - 0.04))
            i = j
        else: i += 1
    out = []
    for s, e in runs:
        x = a[int(s * 16000):int(e * 16000)]
        n = 4096 if len(x) >= 4096 else 2048
        P = np.mean([np.abs(np.fft.rfft(x[i:i + n] * np.hanning(n))) ** 2 for i in range(0, len(x) - n + 1, n // 4)], axis=0)
        L = 10 * np.log10(P + 1e-12); f = np.fft.rfftfreq(n, 1 / 16000)
        base = np.array([np.median(L[max(i - 40, 0):i + 40]) for i in range(len(L))])
        prom = L - base
        band = np.where((f > 80) & (f < 3000))[0]
        peaks = [i for i in band if prom[i] > 15 and prom[i] == prom[max(i - 5, 0):i + 6].max()]
        peaks = sorted(peaks, key=lambda i: -prom[i])[:6]
        out.append({"start": round(s, 2), "end": round(e, 2), "rms_db": round(float(20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-9)), 1),
                    "tonal_peaks_hz": [int(f[i]) for i in peaks], "tonal_peak_count": int(sum(prom[i] > 15 and prom[i] == prom[max(i - 5, 0):i + 6].max() for i in band))})
    res[k] = out
    print(k)
    for r in out: print("  ", r)
    # zoom: pauses only, concatenated, normalised
    cat = np.concatenate([a[int(s * 16000):int(e * 16000)] for s, e in runs]); cat = cat / (np.abs(cat).max() + 1e-9)
    S = np.array([np.abs(np.fft.rfft(cat[i:i + 2048] * np.hanning(2048)))[:384] for i in range(0, len(cat) - 2048, 160)]).T
    L = 20 * np.log10(S + 1e-6); L = np.clip((L - (L.max() - 60)) / 60, 0, 1)
    img = Image.fromarray((L[::-1] * 255).astype(np.uint8)).resize((max(len(cat) // 80, 400), 384)).convert("RGB")
    d = ImageDraw.Draw(img); x = 0
    for s, e in runs:
        d.text((x + 2, 2), f"{s:.1f}s", fill=(255, 255, 0)); x += int((e - s) * 200); d.line([(x, 0), (x, 383)], fill=(255, 0, 0))
    img.save(f"{W}/sheets/pauses_{k}.png")
json.dump(res, open(f"{W}/evidence/pauses.json", "w"), indent=1)
