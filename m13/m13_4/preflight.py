"""Read-only: resolved Discord tool surface and plugin hooks. Calls the guard once with an unlisted tool (audit platform "preflight")."""
import os, sys
root = os.path.expanduser("~/.hermes"); os.environ["HERMES_HOME"] = root
from hermes_cli.plugins import discover_plugins, get_plugin_manager
discover_plugins()
from hermes_cli.config import load_config
from hermes_cli.tools_config import _get_platform_tools
import model_tools
from tools.mcp_tool_discovery import discover_mcp_tools
browser = [t for t in discover_mcp_tools() if t.startswith("mcp__pw__")]
cfg = load_config(); ts = sorted(_get_platform_tools(cfg, "discord")); print("toolsets:", ts)
os.environ["HERMES_SESSION_PLATFORM"] = "discord"
n = lambda d: sorted(x["function"]["name"] for x in d)
shown = model_tools.get_tool_definitions(enabled_toolsets=ts, quiet_mode=True)
allt = model_tools.get_tool_definitions(enabled_toolsets=ts, quiet_mode=True, skip_tool_search_assembly=True)
print("model-facing:", n(shown)); print("reachable:", n(allt))
import hermes_plugins.discord_guard as g
uncovered = sorted(t for t in set(n(allt)) - g.ALLOWED if not t.startswith((g.policy.PW_PREFIX, g.policy.KWIN_PREFIX)))
print("not in allowlist:", uncovered)
from tools import approval as A, terminal_tool as T
print("patched:", T._check_all_guards.__name__, A.check_execute_code_guard.__name__, A.resolve_gateway_approval_card.__name__)
from plugins.platforms.discord import adapter
# pass / fail verdict (used by hermes-safe-update): every tool covered, internals patched, guard hook live
from hermes_cli.plugins import get_pre_tool_call_block_message
os.environ["HERMES_SESSION_PLATFORM"] = "preflight"
checks = {
    "allowlist_covers_tools": not uncovered,
    "browser_tools_present": bool(browser) and any(t.startswith("mcp__pw__") for t in n(allt)),
    "browser_submit_needs_button": g.policy.pw_gate().gate_reason("browser_file_upload", {}, {}) is not None,
    "execution_tools_present": {"terminal", "write_file", "execute_code"} <= set(n(allt)),
    "native_guards_patched": T._check_all_guards.__name__ == "terminal_guard" and A.check_execute_code_guard.__name__ == "code_guard",
    "guard_hook_blocks_unlisted_tool": bool(get_pre_tool_call_block_message("computer_use", {})),
    "plugin_enabled_in_config": "discord-guard" in ((cfg.get("plugins") or {}).get("enabled") or []),
}
from hermes_cli.plugins import has_hook
from hermes_cli.commands import COMMAND_REGISTRY
from hermes_plugins.discord_guard import slash as S
extra = (((cfg.get("gateway") or {}).get("platforms") or {}).get("discord") or {}).get("extra") or {}
checks["slash_guard_live"] = has_hook("pre_gateway_dispatch") and all(S.blocked_reason(c, "") for c in ("yolo", "approvals", "update", "sethome"))
checks["slash_admin_is_the_approver"] = [str(u) for u in extra.get("allow_admin_from") or []] == [str(u) for u in (cfg.get("approvals") or {}).get("approvers") or []] \
    and extra.get("group_allow_admin_from") == extra.get("allow_admin_from")
print("unclassified slash commands (refused until added to slash.py):", sorted(c.name for c in COMMAND_REGISTRY if c.name not in S.ALLOWED | set(S.BLOCKED)))
print("checks:", checks)
print("PREFLIGHT PASS" if all(checks.values()) else "PREFLIGHT FAIL")
