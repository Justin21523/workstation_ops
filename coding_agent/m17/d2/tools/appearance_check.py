#!/usr/bin/python3
"""M17 D2 step 3 checks on the sandbox screenshots (shots/sbx_<app>.png, 1200x800 logical crops).
a) titlebar / menu-toolbar band / body colours vs the colour scheme in kdeglobals (read from the appearance snapshot = read-only copy of the host file)
b) pixel height of the tallest text run in the menu/toolbar band (the number to compare with the host's same row; host side: see host_compare.py)
c) no white-background window: share of near-white pixels and dominant-colour luminance.
usage: appearance_check.py <out.json>"""
import configparser, json, sys, collections
import numpy as np
from PIL import Image
SH = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/shots"
KG = "/mnt/c/ai_tools/mcp-desktop/appearance/kdeglobals"
c = configparser.RawConfigParser(strict=False); c.optionxform = str; c.read(KG)
col = lambda s, k: tuple(int(v) for v in c[s][k].split(","))
WIN, VIEW, BTN = col("Colors:Window", "BackgroundNormal"), col("Colors:View", "BackgroundNormal"), col("Colors:Button", "BackgroundNormal")
HDR = col("Colors:Header", "BackgroundNormal") if c.has_section("Colors:Header") else WIN
WM_ACT = col("WM", "activeBackground"); FG = col("Colors:Window", "ForegroundNormal")
ALL = {"Window": WIN, "View": VIEW, "Button": BTN, "Header": HDR, "WM.active": WM_ACT}
near = lambda a, b, t=3: all(abs(int(x) - int(y)) <= t for x, y in zip(a, b))

def top_colors(a, n=3):
    cnt = collections.Counter(tuple(int(v) for v in t) for t in a.reshape(-1, 3)[::3]); return [k for k, _ in cnt.most_common(n)]

def dominant(a, mask=None):
    px = a.reshape(-1, 3) if mask is None else a[mask]
    cnt = collections.Counter(tuple(int(v) for v in t) for t in px[::3]); return cnt.most_common(1)[0][0]

def band_text_height(a, y0, y1):
    """tallest vertical run of rows that contain text-coloured (bright) pixels, restricted to a horizontal span of the band"""
    sub = a[y0:y1]; bright = (sub.min(axis=2) > 150)           # light text on dark scheme
    best = 0
    for x0 in range(0, a.shape[1] - 120, 120):                  # per 120-px column window, so icons/separators do not merge runs
        rows = bright[:, x0:x0 + 120].any(axis=1); run = mx = 0
        for r in rows:
            run = run + 1 if r else 0; mx = max(mx, run)
        best = max(best, mx)
    return best

res = {"scheme": {k: list(v) for k, v in ALL.items()}, "apps": {}}
for app in ("kate", "dolphin", "konsole", "systemsettings", "gtk4"):
    a = np.asarray(Image.open(f"{SH}/sbx_{app}.png").convert("RGB")).astype(int)
    h, w, _ = a.shape
    title = tuple(int(v) for v in np.median(a[4:8, 250:450].reshape(-1, 3), axis=0))
    band = dominant(a[44:96]); body = dominant(a[120:])
    white = float((a.min(axis=2) >= 235).mean()); lum = 0.2126 * body[0] + 0.7152 * body[1] + 0.0722 * body[2]
    r = {"titlebar_rgb": title, "band_rgb": band, "body_rgb": body, "near_white_share": round(white, 4), "body_luma": round(lum, 1),
         "menu_text_px_height": band_text_height(a, 44, 96) if app != "gtk4" else None}
    if app != "gtk4":
        r["a_titlebar_matches_WM_active_or_Header"] = near(title, WM_ACT) or near(title, HDR)      # Breeze decoration paints Colors:Header (41,44,48); [WM] activeBackground is the fallback
        r["band_top3"] = top_colors(a[44:96]); r["a_band_matches_Window_or_View_or_Header"] = any(near(t3, x) for t3 in r["band_top3"] for x in (WIN, VIEW, HDR, BTN))
        r["a_body_matches_scheme"] = any(near(body, x) for x in ALL.values()) or app == "konsole"        # Konsole body = terminal profile colours, not kdeglobals
    r["c_no_white_window"] = white < 0.03 and lum < 90
    res["apps"][app] = r
res["a_pass"] = all(v.get(k, True) for v in res["apps"].values() for k in ("a_titlebar_matches_WM_active_or_Header", "a_band_matches_Window_or_View_or_Header", "a_body_matches_scheme"))
res["c_pass"] = all(v["c_no_white_window"] for v in res["apps"].values())
json.dump(res, open(sys.argv[1], "w"), indent=1); print(json.dumps(res, indent=1))
