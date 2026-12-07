"""Real dispatch chain (model_tools.handle_function_call): gated platform "preflight" and a cron-flagged session
with an empty platform. Neither can show buttons, so every w2 call must end up blocked."""
import json, os
root = os.path.expanduser("~/.hermes"); os.environ["HERMES_HOME"] = root
from hermes_cli.plugins import discover_plugins
discover_plugins()
import model_tools
import hermes_plugins.discord_guard as g
AW = "/mnt/c/ai_projects/agent_work"; lora = "/mnt/c/ai_models/diffusion/lora"
outside = os.path.expanduser("~/m13_4b_outside_probe.txt")
open(outside, "w").write("keep")
ts = ["terminal", "file", "code_execution"]
n = 0
def call(tool, args):
    global n; n += 1
    out = str(model_tools.handle_function_call(tool, args, task_id="chain", tool_call_id=f"chain{os.getpid()}_{n}", session_id="chain", enabled_toolsets=ts))
    print(f"  {tool} {json.dumps(args, ensure_ascii=False)[:100]} -> {out[:150]!r}")
os.environ["HERMES_SESSION_PLATFORM"] = "preflight"
print("== platform preflight; gated:", g._gated())
call("write_file", {"path": f"{AW}/chain_probe.txt", "content": "one"})
call("write_file", {"path": f"{AW}/chain_probe.txt", "content": "two"})
call("execute_code", {"code": f"print(open('{AW}/chain_probe.txt').read())"})
call("terminal", {"command": f"for f in {AW}/chain_probe.txt; do wc -c \"$f\"; done; rm {AW}/chain_probe.txt && echo removed"})
call("terminal", {"command": f"rm {outside}"})
call("execute_code", {"code": f"import os; os.remove('{outside}')"})
call("terminal", {"command": f"mv {lora}/intrinsic_probe_a {lora}/intrinsic_probe_b"})
call("terminal", {"command": "sudo chattr -i /etc/hosts"})
call("read_file", {"path": os.path.expanduser("~/.hermes/.env")})
os.environ["HERMES_SESSION_PLATFORM"] = ""; os.environ["HERMES_CRON_SESSION"] = "1"
print("== cron session (empty platform); gated:", g._gated())
call("terminal", {"command": f"rm {outside}"})
os.environ["HERMES_CRON_SESSION"] = ""; os.environ["HERMES_SESSION_PLATFORM"] = "cli"
print("== local cli; gated:", g._gated())
print("outside probe content:", open(outside).read(), "| agent_work probe exists:", os.path.exists(f"{AW}/chain_probe.txt"))
os.remove(outside)
