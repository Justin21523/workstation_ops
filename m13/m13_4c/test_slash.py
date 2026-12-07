"""Real plugin hook chain (hermes_cli.plugins.ainvoke_hook) with real MessageEvent / SessionSource objects."""
import asyncio, os, time, types, sys
os.environ["HERMES_HOME"] = os.path.expanduser("~/.hermes")
from hermes_cli.plugins import discover_plugins, ainvoke_hook, get_plugin_command_handler
discover_plugins()
from gateway.platforms.event import MessageEvent
from gateway.session_context import set_session_vars
from gateway.config import Platform
from gateway.session import SessionSource
from hermes_cli.commands import COMMAND_REGISTRY, resolve_command
import hermes_plugins.discord_guard.slash as S
sent = []
class Adapter:
    async def send(self, chat_id, content, reply_to=None, metadata=None):
        sent.append((chat_id, content)); return types.SimpleNamespace(success=True)
gateway = types.SimpleNamespace(adapters={Platform("discord"): Adapter()}, _is_user_authorized=lambda s: s.user_id == "ok",
                                _is_user_authorized_for_source=lambda s: s.user_id == "ok")
def event(text, user="ok"):
    return MessageEvent(text=text, source=SessionSource(platform=Platform("discord"), chat_id="1", chat_type="dm", user_id=user))
fails = 0
async def main():
    global fails
    blocked = ["/yolo", "/approvals off", "/update", "/sethome", "/set-home", "/codex-runtime", "/codex_runtime on", "/rollback 1", "/skills install x",
               "/kanban create x", "/curator run", "/refine", "/memory approval off", "/debug upload share", "/queue /yolo", "/q please /yolo", "/bg /approvals off",
               "/steer /yolo", "/loop 5m /yolo", "/config set approvals.mode off", "/plugins update", "/tools disable x", "/toolsets", "/reload", "/cron list", "/YOLO"]
    quick = ["/ws", "/h3", "/jobs", "/llm", "/model", "/llm status", "/model nonsense", "/cancel", "/cancel ../x"]
    passed = ["/new", "/reset", "/status", "/retry", "/undo", "/compress", "/stop", "/usage", "/help", "/whoami", "/approve", "/deny", "/memory pending", "/debug",
              "/queue check the log in /tmp please", "/some-skill-name do it", "/background hello"]
    for group, texts, want in (("blocked", blocked, "hard_deny"), ("quick", quick, "auto"), ("pass", passed, None)):
        for text in texts:
            n = len(sent); t = time.monotonic()
            res = [r for r in await ainvoke_hook("pre_gateway_dispatch", event=event(text), gateway=gateway, session_store=None) if r]
            dt = time.monotonic() - t
            got = res[0]["reason"].split()[-1] if res and res[0].get("action") == "skip" else None
            ok = got == want and (want is None) == (len(sent) == n)
            fails += not ok
            if group == "quick" or not ok:
                print(f"{'ok ' if ok else 'FAIL'} {text!r} -> {got} {dt:.2f}s | {sent[-1][1][:110]!r}" if len(sent) > n else f"{'ok ' if ok else 'FAIL'} {text!r} -> {got} {res}")
        print(group, len(texts))
    n = len(sent)
    res = [r for r in await ainvoke_hook("pre_gateway_dispatch", event=event("/yolo", user="stranger"), gateway=gateway, session_store=None) if r]
    ok = not res and len(sent) == n; fails += not ok; print("stranger ignored here:", ok)
    unclassified = sorted(c.name for c in COMMAND_REGISTRY if c.name not in S.ALLOWED | set(S.BLOCKED))
    overlap = sorted(S.ALLOWED & set(S.BLOCKED))
    print("registry", len(COMMAND_REGISTRY), "unclassified", unclassified, "overlap", overlap); fails += bool(unclassified or overlap)
    for name in S.QUICK:
        fails += get_plugin_command_handler(name) is None or resolve_command(name) is not None
    print("plugin commands registered:", [n for n in S.QUICK if get_plugin_command_handler(n)])
    print("failures", fails)
asyncio.run(main())
sys.exit(1 if fails else 0)
