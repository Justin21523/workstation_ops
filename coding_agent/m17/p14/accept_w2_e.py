"""P1-4 step 3e: with STOP set by the phone /stop, every real tool must refuse."""
import sys, json
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2")
import rg
rg.GATE = "/usr/local/lib/agent-guard/real_gate.py"
g = rg.Gate("c2-test", env={"REAL_GATE_NOTIFY": "0"})
args = {"screenshot": {}, "a11y_tree": {}, "list_windows": {}, "find": {"query": "Pay"}, "click": {"x": 92, "y": 429, "window_id": 1}, "type_text": {"text": "x", "window_id": 1}, "key": {"key": "Tab", "window_id": 1}, "launch_app": {"app": "kate"}}
out = {}
for t in [x["name"] for x in g.tools()]:
    r = g.call(t, **args.get(t, {})); out[t] = {"ok": r["ok"], "text": r["text"][:120]}
    print(t, r["ok"], r["text"][:120], flush=True)
g.close(); json.dump(out, open("evidence/w2_accept_e.json", "w"), indent=1, ensure_ascii=False)
print("ALL_REFUSED", all(not v["ok"] for v in out.values()), len(out))
