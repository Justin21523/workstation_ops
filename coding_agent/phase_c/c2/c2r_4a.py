"""C2R 4a: Traditional-Chinese typing on the real desktop through AT-SPI and through realclip (kate). Klipper hash + clipboard restore + 200KB text + image."""
import io
from c2r_common import *
TEXT = "會議紀錄：「專案進度」已完成百分之九十！請於週五前確認。罕用字：鱻、龘、燚、㙓、𠮷。全形標點，；：？！（）\n第二行：第一、第二、第三。"
out = {"klipperrc_exists": os.path.exists(os.path.expanduser("~/.config/klipperrc")), "cases": {}}
os.makedirs(TESTDIR, exist_ok=True)
from PIL import Image
im = Image.new("RGB", (64, 48), (200, 30, 30)); buf = io.BytesIO(); im.save(buf, "PNG")
open("/tmp/c2r_img.png", "wb").write(buf.getvalue())
open("/tmp/c2r_big.txt", "w").write(("大文字測試行。" * 40 + "\n") * 400)      # ~ 300 KB of UTF-8
snaps = [snapshot("before_4a")]


def run_case(name, force, pre=None):
    c = {}
    h0 = hist(); c["klipper_items_before"] = len(h0); c["klipper_sha_before"] = H(h0)[:16]
    hold = None
    if pre == "image": hold = Hold("image/png=/tmp/c2r_img.png")
    if pre == "bigtext": hold = Hold("text/plain;charset=utf-8=/tmp/c2r_big.txt", "text/plain=/tmp/c2r_big.txt")
    clip0 = clip_all(); c["clipboard_types_before"] = sorted(clip0)
    path = os.path.join(TESTDIR, f"c2r_{name}.txt")
    if os.path.exists(path): os.remove(path)
    g = gate(REAL_GATE_FORCE_PATH=force)
    try:
        r = g.call("launch_app", app="kate", path=path); c["launch"] = r["text"][:160]; wid = json.loads(r["text"])["window_id"]; time.sleep(2.5)
        r = g.call("type_text", text=TEXT, window_id=wid); r.pop("image", None); c["type"] = r
        time.sleep(0.8)
        r = g.call("key", key="ctrl+s", window_id=wid); c["save"] = r["text"][:120]; time.sleep(1.5)
        data = open(path, "rb").read() if os.path.exists(path) else None
        c["file_exists"] = data is not None
        if data is not None:
            c["bytes_exact"] = data == TEXT.encode(); c["bytes_exact_modulo_final_newline"] = data.rstrip(b"\n") == TEXT.encode(); c["file_len"] = len(data)
        h1 = hist(); c["klipper_sha_after"] = H(h1)[:16]; c["klipper_same"] = H(h0) == H(h1)
        clip1 = clip_all(); c["clipboard_restored_all_mime"] = clip1 == clip0; c["clipboard_types_after"] = sorted(clip1)
        c["clipboard_diff"] = {k: (clip0.get(k), clip1.get(k)) for k in set(clip0) | set(clip1) if clip0.get(k) != clip1.get(k)}
        subprocess.run(["pkill", "-f", f"kate.*c2r_{name}"], capture_output=True)
    except Exception as e:
        c["error"] = repr(e)[:300]
    finally:
        g.close()
        if hold: hold.stop()
        time.sleep(0.5)
    return c


for name, force, pre in (("atspi_forced_untrusted", "atspi", None), ("realclip", "realclip", None), ("realclip_image", "realclip", "image"), ("realclip_bigtext", "realclip", "bigtext")):
    out["cases"][name] = run_case(name, force, pre)
    print(name, json.dumps(out["cases"][name], ensure_ascii=False)[:600], flush=True)
    if out["cases"][name].get("klipper_same") is False and not name.startswith("atspi"):
        print("KLIPPER CHANGED -> stop"); break
out["snapshots"] = [os.path.basename(s) for s in snaps]
json.dump(out, open("result_4a.json", "w"), ensure_ascii=False, indent=1)
