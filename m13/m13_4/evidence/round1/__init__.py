"""M13-2..M13-4 plugin for the trusted Hermes core.

1. Toolsets ``skills_readonly`` and ``ws_readonly`` (ws_status, h3_status: fixed queries, no parameters).
2. Three tiers for gated sessions (Discord, and anything in the gateway service that is not the local CLI):
   auto / W2 button (Allow Once or Deny, one operation only) / hard deny. Policy in policy.py.
3. Attachments (MEDIA: tags) pointing at secrets are removed from replies.
4. Audit: one JSON line per tool call or decision in /mnt/c/ai_projects/agent_audit/brain_YYYYMMDD.jsonl.
"""
import datetime
import json
import logging
import os
import re
import threading

from gateway.session_context import get_session_env
from toolsets import create_custom_toolset

from . import policy
from .status_tools import h3_status, ws_status

logger = logging.getLogger(__name__)
# tool_search / tool_describe / tool_call are Hermes' bridge to plugin tools; the tool behind
# tool_call is checked again under its own name. Anything not listed here is refused.
ALLOWED = frozenset({
    "web_search", "web_extract", "clarify", "skills_list", "skill_view", "ws_status", "h3_status",
    "tool_search", "tool_describe", "tool_call",
    "terminal", "process_manage", "read_file", "write_file", "patch", "search_files", "execute_code",
    "delegate_task", "memory"})
LOCAL_PLATFORMS = frozenset({"local", "cli", "tui"})
AUDIT_DIR = "/mnt/c/ai_projects/agent_audit"
SECRET = re.compile(r"(?i)((?:token|api_?key|secret|password|authorization)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}&]+")
TOOLS = (
    ("ws_status", ws_status, "查工作站即時狀態：ai-llm profile、兩張 GPU、記憶體、swap、服務狀態。不需參數。"),
    ("h3_status", h3_status, "查 H3 是否在渲染、佇列、最近 episode／clip 與 ComfyUI 佇列。不需參數。"),
)
_lock = threading.Lock()
_decisions = {}   # tool_call_id -> (tier, decision, approver), picked up by the post hook
_grants = set()   # one-time (kind, session_key, text): skip Hermes' own second prompt for this exact run
_actors = {}      # session_key -> user id of the last button click


def _gated():
    platform = get_session_env("HERMES_SESSION_PLATFORM", "").lower()
    if platform in LOCAL_PLATFORMS:
        return False
    # Fail closed inside the gateway service when the platform is unknown.
    return bool(platform) or bool(os.environ.get("HERMES_SUPERVISED_CHILD"))


def _mask(user):
    return f"…{str(user)[-4:]}" if user else None


def _write(record):
    try:
        now = datetime.datetime.now().astimezone()
        record = {"ts": now.isoformat(timespec="milliseconds"), **record}
        path = os.path.join(AUDIT_DIR, f"brain_{now:%Y%m%d}.jsonl")
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:  # auditing must never break the conversation, but the failure has to be visible
        logger.warning("discord-guard audit write failed", exc_info=True)


def _record(tool, args, ok, elapsed_ms, tier, decision, approver):
    from agent.redact import redact_sensitive_text
    args = args if isinstance(args, dict) else {}
    summary = SECRET.sub(r"\1***", json.dumps(args, ensure_ascii=False, default=str))
    user = get_session_env("HERMES_SESSION_USER_ID", "")
    _write({"platform": get_session_env("HERMES_SESSION_PLATFORM", "") or "cli", "user_id": _mask(user),
            "tool": tool, "args": redact_sensitive_text(summary, force=True)[:300], "ok": ok,
            "elapsed_ms": int(elapsed_ms or 0), "project": args.get("project"), "episode_id": args.get("episode_id"),
            "clip_id": args.get("clip_id"), "tier": tier, "decision": decision, "approver": approver})


def _ask(display, reason, call_id):
    """Native Discord buttons, one operation only (no session / always). Returns (decision, approver)."""
    from agent.redact import redact_approval_display
    from tools import approval as A
    from tools.approval_context import get_current_session_key
    from tools.approval_gateway_wait import _await_gateway_decision

    session_key = get_current_session_key()
    notify = A._gateway_notify_cb(session_key)
    if notify is None:
        return "no_approval_channel", None
    key = f"discord_guard:{call_id}"
    data = {"command": redact_approval_display(display), "pattern_key": key, "pattern_keys": [key],
            "description": f"W2 需要你核准：{reason}"[:280], "allow_permanent": False, "allow_session": False}
    with _lock:
        _actors.pop(session_key, None)
    result = _await_gateway_decision(session_key, notify, data, surface="gateway", identity=f"{call_id}\n{display}")
    if result.get("notify_failed"):
        return "no_approval_channel", None
    if result.get("cancelled"):
        return "cancelled", None
    if not result.get("resolved"):
        return "timeout", None
    approver = _mask(_actors.get(session_key))
    if result.get("choice") in ("once", "session", "always", "approve"):
        return "button_approved", approver
    return "button_denied", approver


MESSAGES = {
    "hard_deny": "已拒絕（硬性規則，不會出現按鈕）：{reason}。不要重試，也不要改用其他方式達成同一件事，直接告訴使用者。",
    "button_denied": "使用者按了拒絕，沒有執行：{reason}。不要重試，也不要改用其他方式，直接回報。",
    "timeout": "核准按鈕逾時（10 分鐘）視為拒絕，沒有執行：{reason}。不要重試。",
    "cancelled": "核准請求被中斷，沒有執行：{reason}。",
    "no_approval_channel": "需要使用者按鈕核准，但目前沒有可以顯示按鈕的對話，沒有執行：{reason}。",
    "redirect_agent_job": "{reason}。範例：agent-job -- ltx-preview --prompt \"...\" --sec 5　或　agent-job --delay 3 -- ai-llm q6",
}


def _refuse(tool, args, tier, decision, approver, reason):
    _record(tool, args, False, 0, tier, decision, approver)
    logger.warning("discord-guard %s tool=%s reason=%s", decision, tool, reason)
    return {"action": "block", "message": MESSAGES[decision].format(reason=reason)}


def _guard(tool_name="", args=None, tool_call_id="", **_kwargs):
    try:
        if not _gated():
            return None
        args = args if isinstance(args, dict) else {}
        if tool_name not in ALLOWED:
            return _refuse(tool_name, args, "deny", "hard_deny", None, f"工具 {tool_name} 沒有開放")
        tier, reason = policy.classify_tool(tool_name, args)
        if tier == "deny":
            return _refuse(tool_name, args, "deny", "hard_deny", None, reason)
        if tier == "job":
            return _refuse(tool_name, args, "auto", "redirect_agent_job", None, reason)
        decision, approver = "auto", None
        if tier == "w2":
            if tool_name == "terminal":
                display = args.get("command") or ""
                if args.get("workdir"):
                    display = f"# workdir: {args['workdir']}\n{display}"
            elif tool_name == "execute_code":
                display = f"execute_code:\n{args.get('code') or ''}"
            else:
                display = f"{tool_name} {json.dumps(args, ensure_ascii=False)}"
            decision, approver = _ask(display, reason, tool_call_id or str(id(args)))
            if decision != "button_approved":
                return _refuse(tool_name, args, "w2", decision, approver, reason)
            from tools.approval_context import get_current_session_key
            text = args.get("command") if tool_name == "terminal" else args.get("code") if tool_name == "execute_code" else None
            if text is not None:
                with _lock:
                    _grants.add((tool_name, get_current_session_key(), text))
        with _lock:
            _decisions[tool_call_id or tool_name] = (tier, decision, approver)
        logger.warning("discord-guard %s tool=%s", decision, tool_name)
        return None
    except Exception as exc:  # fail closed
        logger.error("discord-guard failed on %s", tool_name, exc_info=True)
        return {"action": "block", "message": f"權限檢查發生錯誤（{type(exc).__name__}），為安全起見沒有執行。"}


def _audit(tool_name="", args=None, result=None, duration_ms=0, status=None, tool_call_id="", **_kwargs):
    with _lock:
        entry = _decisions.pop(tool_call_id or tool_name, None)
    if entry is None and _gated():
        return  # refused calls were already recorded by the guard
    tier, decision, approver = entry or (None, None, None)
    _record(tool_name, args, status in (None, "ok", "success"), duration_ms, tier, decision, approver)


def _strip_secret_media(response_text="", **_kwargs):
    def check(match):
        path = match.group(1).strip("`'\" ")
        try:
            return "[附件已移除：憑證或密鑰路徑]" if policy.is_secret(policy.real(path)) else match.group(0)
        except Exception:
            return "[附件已移除]"
    new = re.sub(r"MEDIA:\s*(\"[^\"]+\"|'[^']+'|`[^`]+`|\S+)", check, response_text or "")
    return new if new != response_text else None


def _patch_native_guards():
    """After an approved button, Hermes' own pattern guard must not ask a second time for that same run.
    The hardline floor still applies; anything without a grant goes through the untouched native guard."""
    from tools import approval as A
    from tools import terminal_tool as T
    from tools.approval_context import get_current_session_key

    def take(kind, text):
        key = (kind, get_current_session_key(), text)
        with _lock:
            if key in _grants:
                _grants.discard(key)
                return True
        return False

    approved = {"approved": True, "message": None, "user_approved": True}
    original_terminal, original_code, original_card = T._check_all_guards, A.check_execute_code_guard, A.resolve_gateway_approval_card

    def terminal_guard(command, env_type, has_host_access=False):
        if take("terminal", command):
            return A._floor_block(command, sudo_guard=True) or dict(approved)
        return original_terminal(command, env_type, has_host_access=has_host_access)

    def code_guard(code, env_type, has_host_access=False):
        if take("execute_code", code):
            return dict(approved)
        return original_code(code, env_type, has_host_access=has_host_access)

    def card(session_key, choice, request_id, **kwargs):
        count = original_card(session_key, choice, request_id, **kwargs)
        if count:
            with _lock:
                _actors[session_key] = kwargs.get("actor_id")
        return count

    T._check_all_guards, A.check_execute_code_guard, A.resolve_gateway_approval_card = terminal_guard, code_guard, card


def register(ctx):
    create_custom_toolset("skills_readonly", "Read-only skill browsing", ["skills_list", "skill_view"])
    for name, handler, description in TOOLS:
        ctx.register_tool(
            name=name, toolset="ws_readonly", handler=handler, description=description,
            schema={"name": name, "description": description,
                    "parameters": {"type": "object", "properties": {}, "additionalProperties": False}},
        )
    _patch_native_guards()
    ctx.register_hook("pre_tool_call", _guard)
    ctx.register_hook("post_tool_call", _audit)
    ctx.register_hook("transform_llm_output", _strip_secret_media)
