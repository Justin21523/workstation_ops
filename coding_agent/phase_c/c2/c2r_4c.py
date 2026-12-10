"""C2R 4c: L3 receipts, five scenarios, with the real W2 buttons on Discord (Justin presses on his phone).
Cards in order: (1) shift+Delete in Dolphin -> DENY; (2) same -> APPROVE, then the Delete confirmation button -> APPROVE;
(3) replay the used receipt; (4)+(5) one approved-but-unconsumed receipt R (test hook): changed parameters, then expiry."""
import glob, shutil
from c2r_common import *
RETURN = "--return" in sys.argv
D1 = os.path.join(TESTDIR, "d1"); os.makedirs(D1, exist_ok=True)
for f in ("del_me.txt", "keep.txt"): open(os.path.join(D1, f), "w").write("x")
STORE = os.path.expanduser("~/.local/state/real-desktop")
out = {"cards": [], "scenarios": {}}
h0 = hist(); out["klipper_sha_before"] = H(h0)[:16]
snapshot("before_4c")


def wait_l3(g, tool, **kw):
    """repeat the same call while the gate answers PENDING (owner has not pressed yet)"""
    t_end = time.time() + 40 * 60
    while True:
        r = g.call(tool, **kw)
        if r["ok"] or not r["text"].startswith("PENDING") or time.time() > t_end: return r
        print("   ...waiting for Justin:", r["text"][:90], flush=True)


def pending_cards():
    return sorted(glob.glob(STORE + "/pending/*"))


g = gate("c2-test", REAL_GATE_NOTIFY="1")
try:
    r = g.call("launch_app", app="dolphin", path=D1); wid = json.loads(r["text"])["window_id"]; time.sleep(3)
    g.call("screenshot")
    # select del_me.txt with a plain click (L2, agent window)
    r = g.call("click", x=449, y=228, window_id=wid); out["select_click"] = [r["ok"], r["text"][:120]]; time.sleep(1)
    # ---- scenario 1: key shift+delete, Justin presses DENY
    print("S1: waiting for Justin to press DENY on the first card", flush=True)
    r1 = wait_l3(g, "key", key="shift+delete", window_id=wid)
    out["scenarios"]["1_deny"] = {"result": [r1["ok"], r1["text"][:200]], "file_still_there": os.path.exists(os.path.join(D1, "del_me.txt"))}
    out["cards"] += [os.path.basename(p) for p in glob.glob(STORE + "/pending/*.denied")]
    print(json.dumps(out["scenarios"]["1_deny"], ensure_ascii=False), flush=True)
    # ---- scenario 2: retry -> APPROVE
    print("S2: waiting for Justin to press APPROVE (card for shift+delete)", flush=True)
    time.sleep(1)
    r2 = wait_l3(g, "key", key="shift+delete", window_id=wid)
    out["scenarios"]["2_approve_key"] = {"result": [r2["ok"], r2["text"][:200]]}
    time.sleep(2)
    # the confirmation dialog: find its window and the Delete button
    ws = json.loads(g.call("list_windows")["text"])
    dlg = [w for w in ws if "dolphin" in (w.get("class") or "").lower() and w["window_id"] != wid]
    out["scenarios"]["2_approve_key"]["dialog_windows"] = [w.get("title") for w in dlg]
    if dlg:
        did = dlg[0]["window_id"]
        t = g.call("a11y_tree", window_id=did, interactive_only=True)["text"]
        import re
        idx = None
        try:
            for n in json.loads(t)["accessibility_tree"]:
                if (n.get("name") or "").strip().lower().startswith("delete") and n.get("role") in ("push button", "button"): idx = n["index"]
        except Exception as e: out["scenarios"]["2_approve_key"]["tree_err"] = repr(e)
        out["scenarios"]["2_approve_key"]["delete_button_index"] = idx
        if idx is not None:
            print("S2b: waiting for Justin to press APPROVE (Delete confirmation click)", flush=True)
            r2b = wait_l3(g, "click", element_index=idx, window_id=did)
            out["scenarios"]["2_approve_click"] = {"result": [r2b["ok"], r2b["text"][:200]]}
    time.sleep(2)
    out["scenarios"]["2_approve_click"] = out["scenarios"].get("2_approve_click", {}); out["scenarios"]["2_approve_click"]["file_deleted"] = not os.path.exists(os.path.join(D1, "del_me.txt"))
    out["scenarios"]["2_approve_click"]["keep_still_there"] = os.path.exists(os.path.join(D1, "keep.txt"))
    used = glob.glob(STORE + "/receipts/*.used"); out["used_receipts"] = [os.path.basename(u) for u in used]
    print(json.dumps(out["scenarios"], ensure_ascii=False)[:800], flush=True)
    # ---- scenario 3: replay a used receipt
    if used:
        rid = os.path.basename(used[0])[:-5]
        r3 = g.call("key", key="shift+delete", window_id=wid, receipt=rid)
        out["scenarios"]["3_replay"] = {"result": [r3["ok"], r3["text"][:200]]}
        # tool-mismatch replay too
        r3b = g.call("key", key="shift+delete", window_id=wid, receipt=rid)
        print("S3", out["scenarios"]["3_replay"], flush=True)
finally:
    g.close()
json.dump(out, open("result_4c_part1.json", "w"), ensure_ascii=False, indent=1)
