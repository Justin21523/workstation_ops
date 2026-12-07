"""Read-only preflight: Discord tool surface, guard decisions, tool outputs, skills discovery. Writes no audit lines."""
import json, os, sys
root = os.path.expanduser("~/.hermes"); os.environ["HERMES_HOME"] = root
from hermes_cli.plugins import discover_plugins, get_pre_tool_call_block_message as blk
discover_plugins()
from hermes_cli.config import load_config
from hermes_cli.tools_config import _get_platform_tools
import model_tools
cfg = load_config(); ts = sorted(_get_platform_tools(cfg, "discord")); print("discord toolsets:", ts)
os.environ["HERMES_SESSION_PLATFORM"] = "discord"
names = lambda d: sorted(x["function"]["name"] for x in d)
shown = model_tools.get_tool_definitions(enabled_toolsets=ts, quiet_mode=True)
allt = model_tools.get_tool_definitions(enabled_toolsets=ts, quiet_mode=True, skip_tool_search_assembly=True)
print("model-facing:", names(shown)); print("reachable:", names(allt))
for d in shown:
    if d["function"]["name"] == "tool_call": print("bridge listing:", d["function"]["description"][-600:])
for d in allt:
    if d["function"]["name"] in ("ws_status", "h3_status"): print("schema", d["function"]["name"], json.dumps(d["function"]["parameters"]))
for t in ("terminal", "execute_code", "write_file", "patch", "cronjob_manage", "delegate_task", "computer_use", "skill_manage", "memory", "ws_status", "h3_status"):
    print("guard", t, "->", "BLOCK" if blk(t, {}) else "allow")
from tools.skills_tool import skills_list, skill_view
s = json.loads(skills_list()); n = [x["name"] for x in s.get("skills", [])]
print("skills total", len(n), "trusted visible:", [x for x in ("workstation-status", "ai-llm", "ltx-preview", "asset3d", "motion3d", "h3-studio") if x in n])
print("archived still visible:", [x for x in ("model-switcher", "openclaw-monitor", "openclaw-troubleshooting", "system-status", "rocm-health", "comfyui-workflow") if x in n])
for x in ("asset3d", "h3-studio"):
    v = json.loads(skill_view(x)); print("skill_view", x, v.get("success"), "trusted path" , "agent_skills/trusted" in json.dumps(v))
import hermes_plugins.discord_guard.status_tools as st
for f in (st.ws_status, st.h3_status):
    o = f({}); print(f"----- {f.__name__} ({len(o)} chars)"); print(o)
