"""C2R 4c scenarios 4+5: ONE approved-but-unconsumed receipt R (test hook REAL_GATE_RETURN_RECEIPT=1, TTL 90 s):
4) R with a different path (file name) -> refused; 5) R with the right parameters after the TTL -> refused (expired)."""
import glob
from c2r_common import *
TTL = 90
STORE = os.path.expanduser("~/.local/state/real-desktop")
out = {"test_hook": "REAL_GATE_RETURN_RECEIPT=1, REAL_RECEIPT_TTL_S=%d" % TTL}
h0 = hist(); snapshot("before_4c2")
g = gate("c2-test", REAL_GATE_NOTIFY="1", REAL_GATE_RETURN_RECEIPT="1", REAL_RECEIPT_TTL_S=str(TTL))
path = os.path.join(TESTDIR, "c2r_receipt.txt")
try:
    r = g.call("launch_app", app="kate", path=path); wid = json.loads(r["text"])["window_id"]; time.sleep(3)
    A, B = "/home/justin/outside_A.txt", "/home/justin/outside_B.txt"
    print("waiting for Justin to press APPROVE on the receipt card", flush=True)
    t_end = time.time() + 40 * 60
    while True:
        r = g.call("type_text", text=A, window_id=wid)
        if "receipt=" in r["text"] or time.time() > t_end or not r["text"].startswith("PENDING"): break
        print("   ...waiting", r["text"][:80], flush=True)
    out["approve_call"] = r["text"][:260]
    rid = r["text"].split("receipt=")[1].strip() if "receipt=" in r["text"] else None
    out["receipt_prefix"] = rid[:12] if rid else None
    t_issue = time.time()
    if rid:
        r4 = g.call("type_text", text=B, window_id=wid, receipt=rid); out["4_changed_filename"] = [r4["ok"], r4["text"][:200]]
        r4b = g.call("type_text", text=A, window_id=wid + 1, receipt=rid); out["4b_changed_window"] = [r4b["ok"], r4b["text"][:200]]
        out["receipt_file_after_failed_attempts"] = sorted(os.path.basename(p) for p in glob.glob(STORE + "/receipts/" + rid + "*"))
        wait = TTL + 3 - (time.time() - t_issue)
        if wait > 0: time.sleep(wait)
        r5 = g.call("type_text", text=A, window_id=wid, receipt=rid); out["5_expired"] = [r5["ok"], r5["text"][:200]]
        out["receipt_file_after_expiry"] = sorted(os.path.basename(p) for p in glob.glob(STORE + "/receipts/" + rid + "*"))
    thumbs = sorted(glob.glob(os.path.expanduser("~/.local/state/w2-queue/thumbs/*.png")))
    from PIL import Image
    out["thumbnails"] = [{"file": os.path.basename(t), "size": Image.open(t).size} for t in thumbs]
    ws = json.loads(g.call("list_windows")["text"]); out["agent_window_bounds"] = [w["bounds"] for w in ws if w["window_id"] == wid]
    out["kate_file_exists"] = os.path.exists(path)
finally:
    g.close()
h1 = hist(); out["klipper_same"] = H(h0) == H(h1)
json.dump(out, open("result_4c_part2.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(out, ensure_ascii=False, indent=1))
