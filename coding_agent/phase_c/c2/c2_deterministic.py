import sys, json, time, subprocess, hashlib, os
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2"); sys.path.insert(0, "/mnt/c/ai_tools/real-desktop")
from rg import Gate
KL = ["busctl", "--user", "--json=short", "call", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"]
def hist():
    out = []
    for i in range(60):
        r = subprocess.run(KL + ["getClipboardHistoryItem", "i", str(i)], capture_output=True, text=True)
        try: v = json.loads(r.stdout)["data"][0]
        except Exception: break
        if v == "" and i > 0: break
        out.append(v)
    return out
H = lambda x: hashlib.sha256(json.dumps(x, ensure_ascii=False).encode()).hexdigest()
TEXT = "會議紀錄：「專案進度」已完成百分之九十！請於週五前確認。罕用字：鱻、龘、燚、㙓、𠮷。全形標點，；：？！（）"
PATH = os.path.expanduser("~/agent_real_test/c2.txt")
out = {"klipperrc_exists": os.path.exists(os.path.expanduser("~/.config/klipperrc"))}
h0 = hist(); out["klipper_items_before"] = len(h0); out["klipper_sha_before"] = H(h0)
clip0 = subprocess.run(["wl-paste", "--no-newline"], capture_output=True).stdout
g = Gate()
r = g.call("launch_app", app="kate", path=PATH); out["launch"] = r["text"][:200]; wid = json.loads(r["text"])["window_id"]; time.sleep(2)
r = g.call("type_text", text=TEXT, window_id=wid); out["type"] = r; out["type"].pop("image")
time.sleep(0.8)
r = g.call("key", key="ctrl+s", window_id=wid); out["save"] = r["text"]; time.sleep(1.5)
data = open(PATH, "rb").read() if os.path.exists(PATH) else None
out["file_exists"] = data is not None
if data is not None:
    out["bytes_exact"] = data == TEXT.encode(); out["bytes_exact_modulo_final_newline"] = data.rstrip(b"\n") == TEXT.encode(); out["file_len"] = len(data)
h1 = hist(); out["klipper_sha_after"] = H(h1); out["klipper_same"] = H(h0) == H(h1)
clip1 = subprocess.run(["wl-paste", "--no-newline"], capture_output=True).stdout
out["clipboard_restored"] = clip1 == clip0; out["clipboard_len_before_after"] = [len(clip0), len(clip1)]
g.close()
json.dump(out, open("c2_deterministic.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(out, ensure_ascii=False)[:1200])
