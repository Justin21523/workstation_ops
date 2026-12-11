#!/usr/bin/python3
"""M17 D2 step 3, PHYSICAL side (run after Justin has Dolphin/Konsole/Kate/System Settings visible, e.g. each raised in turn - this script never touches the
desktop): one read-only spectacle screenshot (isolated XDG_CONFIG_HOME so spectaclerc is not rewritten), crops each visible window by its geometry,
measures the same numbers as appearance_check.py (titlebar colour, menu/toolbar band colours, tallest text run in px at the LOGICAL scale) and prints them next to the sandbox values.
usage: host_compare.py   (needs the sandbox shots in ../shots and appearance_check.json)"""
import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image
import host_state
SH = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2"
before = host_state.state(); tmp = tempfile.mkdtemp(); out = f"{SH}/shots/host_full_compare.png"
subprocess.run(["spectacle", "-b", "-n", "-f", "-o", out], env=dict(os.environ, XDG_CONFIG_HOME=tmp), capture_output=True, timeout=40)
after = host_state.state(); ok = all(before[k] == after[k] for k in ("host_windows", "klipper_sha", "fcitx5_alive", "spectaclerc_sha", "whitelist"))
im = Image.open(out).convert("RGB"); sc = im.size[0] / 2259.0
sbx = json.load(open(f"{SH}/evidence/appearance_check.json"))["apps"]; res = {"host_guard_ok": ok, "apps": {}}
def sh(c): return subprocess.run(c, capture_output=True, text=True).stdout.strip()
for app, cls in (("kate", "org.kde.kate"), ("dolphin", "org.kde.dolphin"), ("konsole", "org.kde.konsole"), ("systemsettings", "systemsettings")):
    for w in sh(["kdotool", "search", "--class", cls]).split():
        g = {k.strip(): v.strip() for k, v in (l.split(":", 1) for l in sh(["kdotool", "getwindowgeometry", w]).splitlines() if ":" in l)}
        try:
            x, y = map(float, g["Position"].split(",")); gw, gh = (float(v) for v in g["Geometry"].split("x"))
        except Exception: continue
        crop = im.crop((round(x * sc), round(y * sc), round((x + gw) * sc), round((y + gh) * sc))).resize((round(gw), round(gh)), Image.LANCZOS)
        a = np.asarray(crop).astype(int); title = tuple(int(v) for v in np.median(a[4:8, 250:450].reshape(-1, 3), axis=0))
        bright = a[44:96].min(axis=2) > 150; best = 0
        for x0 in range(0, a.shape[1] - 120, 120):
            run = mx = 0
            for r in bright[:, x0:x0 + 120].any(axis=1): run = run + 1 if r else 0; mx = max(mx, run)
            best = max(best, mx)
        res["apps"].setdefault(app, []).append({"window": w, "titlebar_rgb": title, "menu_text_px_height": best, "sandbox_titlebar_rgb": sbx[app]["titlebar_rgb"], "sandbox_menu_text_px_height": sbx[app]["menu_text_px_height"],
                                                "height_diff": abs(best - sbx[app]["menu_text_px_height"]), "note": "valid only if this window is actually visible (not covered) in the screenshot"})
json.dump(res, open(f"{SH}/evidence/host_compare.json", "w"), indent=1); print(json.dumps(res, indent=1))
