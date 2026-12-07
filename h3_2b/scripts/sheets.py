#!/usr/bin/env python3
"""6-frame contact sheets per (set, cond), and 4 same-seed C0-vs-C7 comparisons (H3-2 holdout seeds 1-4)."""
import collections, io, subprocess
from PIL import Image, ImageDraw
from items import items, OUT
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"


def row(it, w=300):
    path = f"{OUT}/{it['video']}"
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True).stdout)
    ims = []
    for i in range(6):
        t = (i + 0.5) * dur / 6
        png = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1", "-vf", f"scale={w}:-2", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True).stdout
        im = Image.open(io.BytesIO(png)).convert("RGB"); ImageDraw.Draw(im).text((4, 4), f"{t:.2f}s", fill=(255, 255, 0)); ims.append(im)
    out = Image.new("RGB", (w * 6, ims[0].height + 16), "white")
    for i, im in enumerate(ims): out.paste(im, (i * w, 16))
    ImageDraw.Draw(out).text((4, 2), f"{it['src']} {it['set']} {it['cond']} s{it['idx']} seed ..{str(it['seed'])[-4:]} {it['verdict']} {dur:.2f}s", fill="black")
    return out


def stack(rows, dest):
    out = Image.new("RGB", (rows[0].width, sum(r.height + 4 for r in rows)), (90, 90, 90)); y = 0
    for r in rows: out.paste(r, (0, y)); y += r.height + 4
    out.save(dest, quality=85)


all_items = items(include_parts=True)
groups = collections.defaultdict(list)
for it in all_items: groups[(it["src"], it["set"], it["cond"])].append(it)
for (src, s, c), its in sorted(groups.items()):
    stack([row(i) for i in sorted(its, key=lambda x: x["idx"])], f"{H}/sheets/sheet_{src}_{s}_{c}.jpg"); print(src, s, c, len(its), flush=True)
for idx in (1, 2, 3, 4):
    pair = [next(i for i in all_items if (i["src"], i["set"], i["cond"], i["idx"]) == ("h3_2", "hold8", c, idx)) for c in ("C0", "C7")]
    stack([row(i) for i in pair], f"{H}/sheets/compare_C0_vs_C7_hold8_s{idx}.jpg")
print("DONE")
