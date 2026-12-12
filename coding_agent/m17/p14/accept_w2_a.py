"""P1-4 step 3a: local fake checkout page -> real_gate (the INSTALLED /usr/local/lib/agent-guard/real_gate.py) -> W2 card -> owner presses Deny, then Approve."""
import sys, json, time, os, threading
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2")
import rg
rg.GATE = "/usr/local/lib/agent-guard/real_gate.py"
TESTDIR = os.path.expanduser("~/agent_real_test")
ARGS = sys.argv[1:]
g = rg.Gate("c2-test", env={"REAL_GATE_NOTIFY": "1"})
def checkout():
    return [w for w in json.loads(g.call("list_windows")["text"]) if "heckout" in (w.get("title") or "") or "PAID" in (w.get("title") or "")]
co = checkout()
if not co:
    g.call("launch_app", app="brave-browser", path="file://" + TESTDIR + "/checkout.html"); time.sleep(6); co = checkout()
wid = co[0]["window_id"]; print("window", wid, co[0]["title"], flush=True)
out = {"rounds": []}
for rnd in (ARGS or ["deny", "approve"]):
    res = {}
    def run(): res["r"] = g.call("click", x=92, y=429, window_id=wid)
    t0 = time.time(); th = threading.Thread(target=run); th.start()
    print(f"ROUND {rnd}: click sent at {time.strftime('%T')} - waiting for the owner's {rnd.upper()} in #approvals", flush=True)
    th.join(300)
    r = res.get("r")
    out["rounds"].append({"expect": rnd, "elapsed_s": round(time.time() - t0, 1), "ok": r and r["ok"], "text": r and r["text"][:900], "titles_after": [w["title"] for w in checkout()]})
    print(json.dumps(out["rounds"][-1], ensure_ascii=False), flush=True); time.sleep(3)
g.close(); json.dump(out, open("evidence/w2_accept_a_" + "_".join(ARGS or ["both"]) + ".json", "w"), indent=1, ensure_ascii=False)
