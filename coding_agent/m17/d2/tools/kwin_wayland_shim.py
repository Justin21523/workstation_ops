#!/usr/bin/python3
"""M17 D2 shim (note: kwin_wayland --virtual treats --scale only as a window multiplier, the output stays scale 1; the real scale is set via kwinoutputconfig.json)
M17 D2 shim in front of /usr/bin/kwin_wayland (kwin-mcp calls it by name; only inside the sandbox).
Makes the virtual output match the physical desktop 1:1: --width/--height = the physical output's pixel size and --scale = its scale,
both read from appearance/display.json (written from `kscreen-doctor -j` by appearance_snapshot.py).  Everything else is passed through."""
import json, os, sys
HERE = "/mnt/c/ai_tools/mcp-desktop"
args = sys.argv[1:]
try:
    o = json.load(open(f"{HERE}/appearance/display.json"))["outputs"][0]
    w, h = o["physical"]; sc = o["scale"]
    w, h = int(os.environ.get("KWIN_SHIM_W", w)), int(os.environ.get("KWIN_SHIM_H", h))
except Exception as e:
    print(f"kwin_wayland shim: no display.json ({e}); passing through unchanged", file=sys.stderr); os.execv("/usr/bin/kwin_wayland", ["kwin_wayland", *args])
out, i = [], 0
while i < len(args):
    if args[i] in ("--width", "--height", "--scale"): i += 2; continue
    out.append(args[i]); i += 1
os.execv("/usr/bin/kwin_wayland", ["kwin_wayland", *out, "--width", str(w), "--height", str(h)])   # scale comes from kwinoutputconfig.json, not --scale
