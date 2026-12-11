#!/usr/bin/python3
"""M17 D2 step 2: click-accuracy test.  usage: click_test.py <scale_label> <image_mode: native|physical> <seed> <out.json>
The agent side finds the 20 magenta targets in a screenshot, converts image px -> logical with coordmap (same call chain as desktop_mcp),
clicks with mouse_click, and the PyQt6 app records the window-local logical position it actually received."""
import io, json, os, re, sys, time
import numpy as np
from PIL import Image
from scipy import ndimage
sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop"); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coordmap
from sbx import Sbx, JD

label, mode, seed, outp = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
s = Sbx()
try:
    t, _, e = s.call("session_start"); assert not e, t
    log = f"targets_{label}_{mode}_{seed}.json"; hostlog = f"{JD}/{log}"
    if os.path.exists(hostlog): os.remove(hostlog)
    t, _, e = s.call("launch_app", command=f"python3 /mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools/target_app.py /work/tool_out/desktop-d2test-main/{log} {seed}"); assert not e, t
    time.sleep(5)
    t, imgs, e = s.call("screenshot"); assert not e and imgs, t
    im = Image.open(io.BytesIO(imgs[0])).convert("RGB"); lw, lh = im.size
    space_native = coordmap.parse_space_line(t, lw, lh); assert space_native, t
    if mode == "physical":
        sc = float(re.search(r"scale=([\d.]+)", label).group(1)) if "scale=" in label else 1.0
        pw, ph = round(lw * sc), round(lh * sc); im = im.resize((pw, ph), Image.BICUBIC)
    space = coordmap.Space(space_native.origin_x, space_native.origin_y, space_native.width, space_native.height, im.size[0], im.size[1])
    a = np.asarray(im).astype(float); mag = np.clip(np.minimum(a[..., 0], a[..., 2]) - a[..., 1], 0, 255) / 255.0          # magenta-ness, antialiasing-aware
    lab, n = ndimage.label(mag > 0.5)
    cents = [ndimage.center_of_mass(mag, lab, i) for i in range(1, n + 1)]
    pts_img = [(c[1] + 0.5, c[0] + 0.5) for c in cents]                                                                    # continuous image coords (centre of pixel k = k+0.5)
    glob = [coordmap.image_to_logical(px, py, space) for px, py in pts_img]
    # wait for the app to have written ground truth
    gt = json.load(open(hostlog)); T = gt["targets"]; dpr = gt["dpr"]
    # window origin = translation that aligns detected global centroids with the app's local targets
    best = (-1, None)
    for gx, gy in glob:
        for tx, ty in T:
            ox, oy = gx - tx, gy - ty; m = sum(1 for hx, hy in glob if any(abs(hx - ox - a_) < 3 and abs(hy - oy - b_) < 3 for a_, b_ in T))
            if m > best[0]: best = (m, (ox, oy))
    ox, oy = best[1]; order = []
    for (gx, gy), (px, py) in zip(glob, pts_img):
        j = min(range(len(T)), key=lambda k: (T[k][0] + ox - gx) ** 2 + (T[k][1] + oy - gy) ** 2); order.append(j)
        cx, cy = coordmap.to_int_click(gx, gy)
        t, _, e = s.call("mouse_click", x=cx, y=cy); assert not e, t
        time.sleep(0.25)
    time.sleep(1)
    gt = json.load(open(hostlog)); C = gt["clicks"]
    errs = [(c[0] - T[j][0], c[1] - T[j][1]) for c, j in zip(C, order)]
    res = {"label": label, "image_mode": mode, "seed": seed, "image_size": list(im.size), "logical_size": [lw, lh], "app_dpr": dpr, "targets_detected": len(glob),
           "matched_targets": best[0], "clicks_received": len(C), "per_click_err": [[round(a, 3), round(b, 3)] for a, b in errs],
           "max_abs_axis_err": round(max(max(abs(a), abs(b)) for a, b in errs), 3), "max_euclid_err": round(max((a * a + b * b) ** .5 for a, b in errs), 3),
           "mean_euclid_err": round(sum((a * a + b * b) ** .5 for a, b in errs) / len(errs), 3)}
    res["pass"] = len(glob) == 20 and len(C) == 20 and res["max_abs_axis_err"] <= 1.0 and res["max_euclid_err"] <= 1.0
    json.dump(res, open(outp, "w"), indent=1); print(json.dumps({k: v for k, v in res.items() if k != "per_click_err"}))
finally:
    s.close()
