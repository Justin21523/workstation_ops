#!/usr/bin/env python3
"""6-frame sheet per video (plus raw frames for the detector) and the same-seed C0 vs v3 comparisons."""
import json, os, subprocess, io
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"; OUT = "/mnt/c/ai_tools/comfyui/output"
FR = "/mnt/c/ai_projects/agent_work/h3_3a/frames"


def rows(path):
    return [r for r in map(json.loads, open(path)) if r.get("type") == "render" and r.get("video") and not r.get("void")]


def duration(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True).stdout)


def frames(video, key):
    os.makedirs(f"{FR}/{key}", exist_ok=True)
    p = f"{OUT}/{video}"; d = duration(p); out = []
    for i in range(6):
        f = f"{FR}/{key}/{i}.png"
        if not os.path.exists(f):
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{(i + .5) * d / 6:.2f}", "-i", p, "-frames:v", "1", f], check=True)
        out.append(f)
    return out, d


def sheet(files, label, dest=None, w=360):
    from PIL import Image, ImageDraw
    ims = [Image.open(f).convert("RGB") for f in files]
    ims = [i.resize((w, round(i.height * w / i.width))) for i in ims]
    out = Image.new("RGB", (w * 3, ims[0].height * 2 + 16), "white")
    for n, im in enumerate(ims):
        out.paste(im, ((n % 3) * w, 16 + (n // 3) * im.height))
        ImageDraw.Draw(out).text(((n % 3) * w + 4, 20 + (n // 3) * im.height), str(n + 1), fill=(255, 255, 0))
    ImageDraw.Draw(out).text((4, 2), label, fill="black")
    if dest: out.save(dest, quality=88)
    return out


def all_items():
    items = [{**r, "key": f"v3_{r['set']}_{r['idx']}"} for r in rows(f"{H}/evidence/results.jsonl") if r["set"] != "V3ctl"]
    for r in rows(f"{H}/../h3_2/evidence/results.jsonl"):
        if r["cond"] == "C0" and r["set"] in ("hold8", "ep6") and (r["set"] == "ep6" or r["idx"] <= 4):
            items.append({**r, "key": f"c0_{r['set']}_{r['idx']}"})
    for r in rows(f"{H}/../h3_2b/evidence/results.jsonl"):
        if r["cond"] == "C0" and r["set"] in ("S1", "S3"):
            items.append({**r, "key": f"c0_{r['set']}_{r['idx']}"})
    return items


if __name__ == "__main__":
    os.makedirs(f"{H}/sheets", exist_ok=True)
    items = {}
    for r in all_items():
        files, d = frames(r["video"], r["key"])
        sheet(files, f"{r['key']} seed ..{str(r['seed'])[-4:]} {r.get('verdict')} {d:.2f}s", f"{H}/sheets/{r['key']}.jpg")
        items[r["key"]] = r
    for name, c0, v3 in ([(f"EP7_s{i}", f"c0_hold8_{i}", f"v3_V1_h{i}") for i in range(1, 5)] + [(f"EP6_s{i}", f"c0_ep6_{i}", f"v3_V2e6_e{i}") for i in range(1, 5)]):
        assert items[c0]["seed"] == items[v3]["seed"], name
        from PIL import Image
        a, b = Image.open(f"{H}/sheets/{c0}.jpg"), Image.open(f"{H}/sheets/{v3}.jpg")
        out = Image.new("RGB", (a.width + b.width + 12, max(a.height, b.height)), (200, 0, 0)); out.paste(a, (0, 0)); out.paste(b, (a.width + 12, 0))
        out.save(f"{H}/sheets/compare_{name}_C0_left_v3_right.jpg", quality=88)
    for name, c0, v3 in ([(f"R2_EP7_s{i}", f"c0_hold8_{i}", f"v3_V1r_h{i}") for i in range(1, 5)] + [(f"R2_EP6_s{i}", f"c0_ep6_{i}", f"v3_V2e6r_e{i}") for i in range(1, 5)]):
        if v3 not in items: continue
        assert items[c0]["seed"] == items[v3]["seed"], name
        from PIL import Image
        a, b = Image.open(f"{H}/sheets/{c0}.jpg"), Image.open(f"{H}/sheets/{v3}.jpg")
        out = Image.new("RGB", (a.width + b.width + 12, max(a.height, b.height)), (200, 0, 0)); out.paste(a, (0, 0)); out.paste(b, (a.width + 12, 0))
        out.save(f"{H}/sheets/compare_{name}_C0_left_v3_right.jpg", quality=88)
    print("sheets", len(items))
