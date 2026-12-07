#!/mnt/c/ai_tools/comfyui-next/venv/bin/python
"""M13-6d SDXL regression: 6 baseline seeds on the live ComfyUI (:8188) vs baseline_comfy0.46.2.
usage: regress_sdxl.py <label> [seeds...]   -> evidence/regress_<label>/sdxl/{new_s*.png, result.json, side_by_side.png}
bit-identical (RGB pixel sha256 == PIXEL_SHA256) is best; otherwise SSIM per image must be >= 0.98 (pending_justin_review)"""
import hashlib, json, os, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter
BASE = "/mnt/c/ai_tools/ops/acceptance/baseline_comfy0.46.2"
label = sys.argv[1]; seeds = sys.argv[2:] or ["424242", "1001", "2024", "31337", "777777", "20261123"]
out = f"/mnt/c/ai_projects/workstation_ops/m13/m13_6d/evidence/regress_{label}/sdxl"; os.makedirs(out, exist_ok=True)
subprocess.run(["/mnt/c/ai_tools/comfyui-next/venv/bin/python", "/mnt/c/ai_tools/ops/acceptance/m4a1b_sdxl.py", "gen", label, out, "new_s{seed}", *seeds], check=True)
want = {l.split()[1]: l.split()[0] for l in open(f"{BASE}/PIXEL_SHA256") if l.strip()}
def ssim(a, b):
    a = a.astype(np.float64); b = b.astype(np.float64); c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2; vals = []
    for ch in range(a.shape[2]):
        x, y = a[..., ch], b[..., ch]; mx, my = gaussian_filter(x, 1.5), gaussian_filter(y, 1.5)
        sxx = gaussian_filter(x * x, 1.5) - mx * mx; syy = gaussian_filter(y * y, 1.5) - my * my; sxy = gaussian_filter(x * y, 1.5) - mx * my
        vals.append((((2 * mx * my + c1) * (2 * sxy + c2)) / ((mx * mx + my * my + c1) * (sxx + syy + c2))).mean())
    return float(np.mean(vals))
rows = []
for s in seeds:
    n = f"new_s{s}.png"; A = np.array(Image.open(f"{BASE}/{n}").convert("RGB")); B = np.array(Image.open(f"{out}/{n}").convert("RGB"))
    ph = hashlib.sha256(B.tobytes()).hexdigest(); same = ph == want[n]
    rows.append({"seed": s, "pixel_identical": same, "ssim": 1.0 if same else round(ssim(A, B), 5)})
res = {"label": label, "rows": rows, "all_identical": all(r["pixel_identical"] for r in rows), "min_ssim": min(r["ssim"] for r in rows),
       "pass": all(r["pixel_identical"] or r["ssim"] >= 0.98 for r in rows)}
res["pending_justin_review"] = not res["all_identical"]
if not res["all_identical"]:
    T = 384; sheet = Image.new("RGB", (2 * T + 30, len(seeds) * (T + 30) + 10), "white"); d = ImageDraw.Draw(sheet)
    for i, s in enumerate(seeds):
        y = 10 + i * (T + 30); d.text((10, y), f"seed {s}  0.46.2 (left)  vs  new (right)  ssim={rows[i]['ssim']}", fill="black")
        sheet.paste(Image.open(f"{BASE}/new_s{s}.png").convert("RGB").resize((T, T)), (10, y + 16)); sheet.paste(Image.open(f"{out}/new_s{s}.png").convert("RGB").resize((T, T)), (T + 20, y + 16))
    sheet.save(f"{out}/side_by_side.png")
json.dump(res, open(f"{out}/result.json", "w"), indent=1); print(json.dumps(res))
sys.exit(0 if res["pass"] else 1)
