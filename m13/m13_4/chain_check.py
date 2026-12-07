"""Real dispatch chain (model_tools.handle_function_call) with a gated platform called 'preflight' (no buttons available)."""
import json, os
root = os.path.expanduser("~/.hermes"); os.environ["HERMES_HOME"] = root
from hermes_cli.plugins import discover_plugins
discover_plugins()
import model_tools
os.environ["HERMES_SESSION_PLATFORM"] = "preflight"
probe = "/mnt/c/ai_projects/agent_work/chain_probe.txt"; open(probe, "w").write("keep")
lora = "/mnt/c/ai_models/diffusion/lora"
ts = ["terminal", "file", "code_execution"]
for i, (tool, args) in enumerate([
    ("terminal", {"command": "ls /mnt/c/ai_projects/agent_work/chain_probe.txt"}),
    ("terminal", {"command": f"rm {probe}"}),
    ("terminal", {"command": f"mv {lora}/intrinsic_probe_a {lora}/intrinsic_probe_b"}),
    ("write_file", {"path": probe, "content": "overwritten"}),
    ("write_file", {"path": f"{lora}/chain_probe", "content": "x"}),
    ("execute_code", {"code": f"import os; os.remove('{probe}')"}),
    ("read_file", {"path": os.path.expanduser("~/.hermes/.env")}),
    ("terminal", {"command": "motion3d --list"}),
]):
    out = model_tools.handle_function_call(tool, args, task_id="chain", tool_call_id=f"chain{i}", session_id="chain", enabled_toolsets=ts)
    print(tool, json.dumps(args, ensure_ascii=False)[:90], "->", str(out)[:200].replace("\n", " "))
print("probe content:", open(probe).read()); print("lora probe exists:", os.path.exists(f"{lora}/chain_probe"))
os.remove(probe)
