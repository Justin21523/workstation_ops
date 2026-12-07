def edit(p, pairs):
    s = open(p).read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a[:70], s.count(a))
        s = s.replace(a, b)
    open(p, "w").write(s)
    print("edited", p)
H = "/home/justin/.hermes"
edit(f"{H}/plugins/discord-guard/__init__.py", [
    ("from . import policy\n", "from . import policy, slash\n"),
    ('''def _inbound(event=None, gateway=None, **_kwargs):
    try:
        _plain_direct_messages(gateway)
        source = getattr(event, "source", None)
        if source is None or getattr(source.platform, "value", "") != "discord" or not getattr(event, "media_urls", None):
            return None''', '''def _audit_slash(source, tool, args, decision, seconds, sent):
    _write({"platform": "discord", "user_id": _mask(source.user_id), "tool": tool, "args": SECRET.sub(r"\\1***", args)[:300],
            "ok": sent and decision == "auto", "elapsed_ms": int(seconds * 1000), "tier": "auto" if decision == "auto" else "deny",
            "decision": decision, "approver": None, "llm": False})
    logger.warning("discord-guard %s %s without the LLM in %.2fs", tool, decision, seconds)


async def _inbound(event=None, gateway=None, **_kwargs):
    source = getattr(event, "source", None)
    is_command = False
    try:
        _plain_direct_messages(gateway)
        if source is None or getattr(source.platform, "value", "") != "discord":
            return None
        is_command = bool(event.get_command()) if hasattr(event, "get_command") else False
        if is_command:
            return await slash.handle(event, gateway, _audit_slash)
        if not getattr(event, "media_urls", None):
            return None'''),
    ('''        text = event.text or ""
        if text.lstrip().startswith("/"):
            return None
        saved''', '''        text = event.text or ""
        if text.lstrip().startswith("/"):
            return None
        saved'''),
    ('''    except Exception:  # never block the message because of a convenience feature
        logger.warning("discord-guard inbound hook failed", exc_info=True)
        return None''', '''    except Exception:
        logger.warning("discord-guard inbound hook failed", exc_info=True)
        # fail closed for commands; never block an ordinary message because of a convenience feature
        return {"action": "skip", "reason": "discord-guard command check failed"} if is_command else None'''),
    ('''    ctx.register_hook("pre_gateway_dispatch", _inbound)''', '''    ctx.register_hook("pre_gateway_dispatch", _inbound)
    slash.register(ctx)'''),
])
edit("/mnt/c/ai_tools/agent/agent-job", [
    ('''  agent-job [--delay SECONDS] [--name LABEL] -- <ltx-preview|asset3d|motion3d|ai-llm> [args...]''',
     '''  agent-job [--delay SECONDS] [--name LABEL] [--now] -- <ltx-preview|asset3d|motion3d|img-gen|ai-llm> [args...]
      --now: no chat reply is in progress (a /model command), so an ai-llm switch does not wait for one'''),
    ('''    delay, label = 0, None
    while args and args[0] != "--":
        if''', '''    delay, label, now = 0, None, False
    while args and args[0] != "--":
        if args[0] == "--now":
            now = True
            args = args[1:]
            continue
        if'''),
    ('offset = os.path.getsize(GATEWAY_LOG) if os.path.exists(GATEWAY_LOG) else None',
     'offset = os.path.getsize(GATEWAY_LOG) if os.path.exists(GATEWAY_LOG) and not now else None'),
])
cfg = f"{H}/config.yaml"
s = open(cfg).read()
import re
owner = re.search(r"(?m)^\s*approvers:\s*\n\s*-\s*[\"']?(\d{15,22})", s) or re.search(r"(?m)^\s*approvers:\s*\[\s*[\"']?(\d{15,22})", s)
assert owner, "approver id not found"
o = owner.group(1)
edit(cfg, [('''        slash_commands: false
        allow_admin_from:
          - "0"
        group_allow_admin_from:
          - "0"
''', f'''        slash_commands: true
        allow_admin_from:
          - "{o}"
        group_allow_admin_from:
          - "{o}"
''')])
