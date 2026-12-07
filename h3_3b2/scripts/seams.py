#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""For each assembly preview: last frame before and first frame after every join, side by side."""
import json, subprocess, tempfile
from PIL import Image, ImageDraw
W = "/mnt/c/ai_projects/workstation_ops/h3_3b2"
state = json.load(open(f"{W}/evidence/state.json"))


def duration(path):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True).stdout)


rows_by_group = {}
for key, v in state.items():
    if not (isinstance(v, dict) and v.get("assembly", {}).get("status") == "PASSED"):
        continue
    lengths = [t["end_sec"] - t["start_sec"] if t else None for t in v["assembly"]["trims"]]
    if any(x is None for x in lengths):
        continue
    video, at, tiles = f"{W}/previews/{key}.mp4", 0.0, []
    with tempfile.TemporaryDirectory() as tmp:
        for i, length in enumerate(lengths[:-1]):
            at += length
            pair = []
            for j, t in enumerate((at - 0.09, at + 0.05)):
                f = f"{tmp}/{i}_{j}.png"
                subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", video, "-frames:v", "1", f], check=True)
                pair.append(Image.open(f).convert("RGB").resize((245, 139)))
            tile = Image.new("RGB", (494, 139), "red"); tile.paste(pair[0], (0, 0)); tile.paste(pair[1], (249, 0)); tiles.append(tile)
    if tiles:
        row = Image.new("RGB", (len(tiles) * 510, 155), "white")
        for i, t in enumerate(tiles):
            row.paste(t, (i * 510, 16))
        ImageDraw.Draw(row).text((4, 2), f"{key}: before | after each join", fill="black")
        rows_by_group.setdefault(key.split("_")[0], []).append(row)
for group, rows in rows_by_group.items():
    sheet = Image.new("RGB", (max(r.width for r in rows), sum(r.height for r in rows)), "white")
    y = 0
    for r in rows:
        sheet.paste(r, (0, y)); y += r.height
    sheet.save(f"{W}/sheets/seams_{group}.png"); print(group, sheet.size)
