"""Read-only: config types, served profiles, enabled platforms, and the exact Discord tool list."""
import os, sys, glob, yaml
root = os.path.expanduser("~/.hermes")
os.environ["HERMES_HOME"] = root
from dotenv import load_dotenv
c = yaml.safe_load(open(root + "/config.yaml"))
v = c["tools"]["tool_search"]["enabled"]; print("tool_search.enabled", repr(v), type(v).__name__)
print("model keys", sorted(c["model"]), "| providers", c.get("providers"))
print("platform_toolsets.discord", c["platform_toolsets"]["discord"])
from hermes_cli.profiles import profiles_to_serve, profile_is_standalone
print("served by host gateway:", [n for n, _ in profiles_to_serve(multiplex=True)])
from pathlib import Path
print("ailocal standalone:", profile_is_standalone(Path(root + "/profiles/ailocal")))
load_dotenv(root + "/.env", override=True)
from gateway.config import load_gateway_config
g = load_gateway_config()
for p, pc in g.platforms.items():
    if pc.enabled:
        print("enabled platform:", p.value, "| extra:", {k: pc.extra.get(k) for k in ("slash_commands", "allow_admin_from", "user_allowed_commands", "group_allow_admin_from")})
print("unauthorized_dm_behavior:", g.unauthorized_dm_behavior)
from hermes_cli.plugins import discover_plugins
discover_plugins()
from hermes_cli.config import load_config
from hermes_cli.tools_config import _get_platform_tools
import model_tools
cfg = load_config()
ts = sorted(_get_platform_tools(cfg, "discord"))
print("resolved discord toolsets:", ts)
from gateway.session_context import _VAR_MAP
os.environ["HERMES_SESSION_PLATFORM"] = "discord"
defs = model_tools.get_tool_definitions(enabled_toolsets=ts, disabled_toolsets=(cfg.get("agent") or {}).get("disabled_toolsets") or None, quiet_mode=True)
print("discord model-facing tools:", sorted(d["function"]["name"] for d in defs))
print("raw selected names:", sorted(model_tools._select_tool_names(ts, None, True)))
from hermes_cli.plugins import get_pre_tool_call_block_message as blk
for t in ("terminal", "execute_code", "write_file", "cronjob_manage", "delegate_task", "computer_use", "skill_manage", "memory", "discord", "web_search", "skill_view"):
    print("guard", t, "->", "BLOCK" if blk(t, {}) else "allow")
os.environ["HERMES_SESSION_PLATFORM"] = "cli"
print("guard terminal on cli ->", "BLOCK" if blk("terminal", {}) else "allow")
for n in ("web_search", "web_extract"):
    pass
from agent.web_search_registry import get_active_search_provider, get_active_extract_provider
for lab, f in (("search", get_active_search_provider), ("extract", get_active_extract_provider)):
    try: p = f(); print("web", lab, "backend:", getattr(p, "name", p))
    except Exception as e: print("web", lab, "backend: ?", type(e).__name__, e)
