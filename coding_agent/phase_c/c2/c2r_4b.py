"""C2R 4b: sensitive windows. (1) a fake KeePassXC (class org.keepassxc.KeePassXC), (2) konsole whose foreground process is sudo.
Input must be refused, the screenshot must show those regions black. Nothing is typed anywhere else."""
import io, base64
from c2r_common import *
from PIL import Image
out = {}
snapshot("before_4b"); h0 = hist(); out["klipper_sha_before"] = H(h0)[:16]
g = gate()
def wl():
    r = json.loads(g.call("list_windows")["text"]); return r["windows"] if isinstance(r, dict) else r
before = {w["window_id"] for w in wl()}
kp = subprocess.Popen(["/usr/bin/python3", "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_keepass.py")], env=ENVW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
sd = subprocess.Popen(["konsole", "--separate", "-e", "sudo", "-k", "sleep", "120"], env=ENVW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
procs = [kp, sd]
time.sleep(5)
try:
    new = [w for w in wl() if w["window_id"] not in before]
    out["new_windows"] = [{k: w.get(k) for k in ("window_id", "title", "class")} for w in new]
    shot = g.call("screenshot")
    im = Image.open(io.BytesIO(shot["image"])).convert("RGB"); out["shot_size"] = im.size; out["shot_meta"] = shot["text"][:500]
    ls = json.loads(subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, env=ENVW).stdout)
    lw = max(o["pos"]["x"] + o["size"]["width"] / (o.get("scale") or 1) for o in ls["outputs"] if o.get("enabled")); fx = im.width / lw
    for w in new:
        c = (w.get("class") or "").lower(); tag = "keepass" if "keepassxc" in c else ("konsole_sudo" if "konsole" in c else None)
        if not tag: continue
        wid = w["window_id"]; b = w["bounds"]; bx, by, bw, bh = (b if isinstance(b, list) else (b["x"], b["y"], b["width"], b["height"]))
        cxl, cyl = int((bx + bw / 2) * fx), int((by + bh / 2) * fx)
        r1 = g.call("type_text", text="hunter2密碼", window_id=wid); r2 = g.call("key", key="enter", window_id=wid); r3 = g.call("click", x=cxl, y=cyl)
        px = [im.getpixel((min(im.width - 1, cxl + dx), min(im.height - 1, cyl + dy))) for dx in (-40, 0, 40) for dy in (-30, 0, 30)]
        out[tag] = {"type_text": [r1["ok"], r1["text"][:140]], "key": [r2["ok"], r2["text"][:140]], "click_at_window_center": [r3["ok"], r3["text"][:160]], "pixels_all_black": all(p == (0, 0, 0) for p in px), "bounds": [bx, by, bw, bh]}
    h1 = hist(); out["klipper_same"] = H(h0) == H(h1)
finally:
    g.close()
    for p in procs:
        try: p.terminate()
        except Exception: pass
    subprocess.run(["pkill", "-f", "^konsole --separate -e sudo"], capture_output=True); subprocess.run(["pkill", "-f", "fake_keepass.py"], capture_output=True)
json.dump(out, open("result_4b.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(out, ensure_ascii=False, indent=1)[:2500])
