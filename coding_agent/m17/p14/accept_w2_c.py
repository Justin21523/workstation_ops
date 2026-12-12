"""P1-4 step 3c: with agent-guard-w2 stopped, an L3 click must be DENIED (fail closed)."""
import sys, os, json, time
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2")
import rg
rg.GATE = "/usr/local/lib/agent-guard/real_gate.py"
g = rg.Gate("c2-test", env={"REAL_GATE_NOTIFY": "1"})
def wins(): return [w for w in json.loads(g.call("list_windows")["text"]) if "heckout" in (w.get("title") or "") or "PAID" in (w.get("title") or "")]
g.call("launch_app", app="brave-browser", path="file://" + os.path.expanduser("~/agent_real_test/checkout.html")); time.sleep(6)
w = wins()[0]; assert "PAID" not in w["title"], w["title"]
t0 = time.time(); r = g.call("click", x=92, y=429, window_id=w["window_id"])
out = {"daemon": os.popen("systemctl is-active agent-guard-w2").read().strip(), "socket_exists": os.path.exists("/run/agent-guard/w2.sock"),
       "ok": r["ok"], "text": r["text"][:400], "elapsed_s": round(time.time() - t0, 1), "titles": [x["title"] for x in wins()]}
g.close(); print(json.dumps(out, indent=1, ensure_ascii=False)); json.dump(out, open("evidence/w2_accept_c.json", "w"), indent=1, ensure_ascii=False)
