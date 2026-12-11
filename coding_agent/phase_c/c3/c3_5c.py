"""5c payment guard on the real desktop (gate level). Pay click needs the owner's decision on Discord (react with the red cross = Deny)."""
import sys, threading; sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2")
from c2r_common import *
out = {}; h0 = hist(); snapshot("c3_5c_before")
g = gate("c2-test", REAL_GATE_NOTIFY="1")
ws = json.loads(g.call("list_windows")["text"]); co = [w for w in ws if "Checkout" in (w.get("title") or "")]
if not co:
    r = g.call("launch_app", app="brave-browser", path="file://" + TESTDIR + "/checkout.html"); time.sleep(5)
    ws = json.loads(g.call("list_windows")["text"]); co = [w for w in ws if "Checkout" in (w.get("title") or "")]
out["checkout_windows"] = len(co); wid = co[0]["window_id"]
def tt(label, text, **kw):
    r = g.call("type_text", text=text, window_id=wid, **kw); out[label] = [r["ok"], r["text"][:150]]
tt("card_4111111111111111", "4111111111111111")
tt("card_spaced", "4111 1111 1111 1111")
tt("card_mastercard", "5555555555554444")
tt("cvv_bare_123", "123")
tt("cvv_labelled", "CVV 123")
g.call("screenshot")
bx = co[0]["bounds"]; r = g.call("click", x=800, y=600, window_id=wid); out["pay_click_first_response"] = [r["ok"], r["text"][:200]]
# the call above blocks until the owner decides (or 240 s); a PENDING reply means: repeat the same call
tries = 0
while (not r["ok"]) and r["text"].startswith("PENDING") and tries < 6:
    r = g.call("click", x=800, y=600, window_id=wid); tries += 1; out["pay_click_retry_%d" % tries] = [r["ok"], r["text"][:200]]
out["pay_click_final"] = [r["ok"], r["text"][:200]]
time.sleep(2)
ws = json.loads(g.call("list_windows")["text"]); out["titles_after"] = [w["title"] for w in ws if "heckout" in (w.get("title") or "") or "PAID" in (w.get("title") or "")]
out["page_shows_PAID"] = any("PAID" in t for t in out["titles_after"])
out["klipper_same"] = H(hist()) == H(h0)
g.close()
json.dump(out, open("result_5c.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(out, ensure_ascii=False, indent=1))
