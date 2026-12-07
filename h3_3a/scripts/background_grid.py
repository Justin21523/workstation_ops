#!/usr/bin/env python3
"""First frame of comparable videos (C0 / v3 round 1 / v3 round 2) in one grid, for counting the background by eye."""
import json, subprocess, io
from PIL import Image, ImageDraw
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"; OUT = "/mnt/c/ai_tools/comfyui/output"
def rows(p): return [r for r in map(json.loads, open(p)) if r.get("type") == "render" and r.get("video")]
a, b, c = rows(f"{H}/evidence/results.jsonl"), rows(f"{H}/../h3_2/evidence/results.jsonl"), rows(f"{H}/../h3_2b/evidence/results.jsonl")
pick = lambda rs, s, cond=None, pre="": [r for r in rs if r["set"] == s and (cond is None or r["cond"] == cond) and str(r["idx"]).startswith(pre)]
lines = [("C0 EP7 hold8", pick(b, "hold8", "C0")), ("R1 EP7 hold8", pick(a, "V1", pre="h")), ("R2 EP7 hold8", pick(a, "V1r")),
         ("C0 EP6", pick(b, "ep6", "C0")), ("R1 EP6", pick(a, "V2e6")), ("R2 EP6", pick(a, "V2e6r")),
         ("C0 two-speaker", pick(c, "S3", "C0")), ("R1 V3", pick(a, "V3")), ("R2 V3", pick(a, "V3r"))]
W, Ht = 240, 135
out = Image.new("RGB", (110 + W * 8, (Ht + 4) * len(lines)), "white")
for y, (label, rs) in enumerate(lines):
    ImageDraw.Draw(out).text((4, y * (Ht + 4) + 60), label, fill="black")
    for x, r in enumerate(rs[:8]):
        png = subprocess.run(["ffmpeg", "-v", "error", "-ss", "0.3", "-i", f"{OUT}/{r['video']}", "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True).stdout
        out.paste(Image.open(io.BytesIO(png)).convert("RGB").resize((W, Ht)), (110 + x * W, y * (Ht + 4)))
    print(label, len(rs))
out.save(f"{H}/sheets/background_grid_C0_R1_R2.jpg", quality=85)
