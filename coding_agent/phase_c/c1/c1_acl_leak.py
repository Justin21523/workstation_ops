"""C1: per-job ACL must close after a launcher is SIGKILLed (no cleanup path): reaper cycle <= ~30 s."""
import sys, os, json, time, signal, subprocess; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dd import Desktop
JD = "/mnt/c/ai_projects/agent_work/tool_out/desktop-c1-leak-main"
acl = lambda: next((l.split(":", 2)[2] for l in subprocess.run(["getfacl", "-p", JD], capture_output=True, text=True).stdout.splitlines() if l.startswith("user:agent")), "?")
res = {}
d = Desktop(client="c1-leak"); res["acl_while_running"] = acl()
d.call("session_stop"); d.close(); res["acl_after_normal_close"] = acl()
d = Desktop(client="c1-leak"); d.call("session_start"); res["acl_while_running_2"] = acl()
os.kill(d.p.pid, signal.SIGKILL); d.p.wait(); res["acl_right_after_sigkill"] = acl()
t0 = time.time()
while acl() != "---" and time.time() - t0 < 60: time.sleep(1)
res["acl_closed_after_s_by_gateway_reaper"] = round(time.time() - t0, 1) if acl() == "---" else None
res["ok"] = res["acl_while_running"] == "rwx" and res["acl_after_normal_close"] == "---" and res["acl_closed_after_s_by_gateway_reaper"] is not None
print(json.dumps(res, indent=1)); json.dump(res, open("c1_acl_leak.json", "w"), indent=1)
