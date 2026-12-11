"""M17 D2 step 3 (sandbox side): open Kate, Dolphin, Konsole, System Settings (+ a plain Qt and a GTK4 test window) at the same LOGICAL size and screenshot each."""
import io, json, re, sys, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sbx import Sbx
from PIL import Image
OUT = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/shots"
GTK = "/mnt/c/ai_projects/workstation_ops/coding_agent/m17/d2/tools/gtk4_window.py"
APPS = [("kate", "kate --new"), ("dolphin", "dolphin /tmp"), ("konsole", "konsole"), ("systemsettings", "systemsettings"), ("gtk4", f"python3 {GTK}")]
X, Y, W, H = 100, 80, 1200, 800
meta = {}
s = Sbx()
try:
    s.call("session_start")
    for name, cmd in APPS:
        t, _, e = s.call("launch_app", command=cmd); time.sleep(7)
        t, _, e = s.call("window_geometry")
        wid = None
        for blk in re.split(r"\n(?=- )", t):
            m = re.search(r"id:\s+(\{[0-9a-f-]{36}\})", blk)
            if m and re.search(name.replace("systemsettings", "settings").replace("gtk4", "(python|d2)"), blk.split("\n")[0], re.I): wid = m.group(1)
        meta[name] = {"cmd": cmd, "window_id": wid, "geometry_raw": t[:600]}
        if wid:
            s.call("window_set_geometry", window_id=wid, x=X, y=Y, width=W, height=H); s.call("focus_window", window_id=wid); time.sleep(2.5)
        t, imgs, e = s.call("screenshot"); im = Image.open(io.BytesIO(imgs[0])).convert("RGB")
        im.save(f"{OUT}/sbx_{name}_full.png"); im.crop((X, Y, X + W, Y + H)).save(f"{OUT}/sbx_{name}.png")
        meta[name]["after_geometry"] = s.call("window_geometry", window_id=wid)[0][:300] if wid else None
        if wid: s.call("window_close", window_id=wid); time.sleep(1.5)
finally:
    s.close()
json.dump(meta, open(f"{OUT}/sbx_meta.json", "w"), indent=1)
print(json.dumps({k: (v["window_id"], v["after_geometry"]) for k, v in meta.items()}, indent=1)[:1500])
