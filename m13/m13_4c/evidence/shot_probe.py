"""Real chain: Hermes dispatch -> discord-guard -> pw-mcp-gated -> Playwright in the agent sandbox.
The only stand-in is the Discord button itself (guard._ask), which cannot be pressed from a script."""
import json, os, re, sys, time
os.environ["HERMES_HOME"] = os.path.expanduser("~/.hermes")
from hermes_cli.plugins import discover_plugins
discover_plugins()
from tools.mcp_tool_discovery import discover_mcp_tools
names = discover_mcp_tools()
import model_tools
import hermes_plugins.discord_guard as g
pw = sorted(n for n in names if n.startswith("mcp__pw__"))
print("pw tools:", len(pw))
os.environ["HERMES_SESSION_PLATFORM"] = "preflight"
n = 0
def call(tool, args, show=170):
    global n; n += 1
    t = time.time()
    out = str(model_tools.handle_function_call("mcp__pw__" + tool, args, task_id="web", tool_call_id=f"web{os.getpid()}_{n}", session_id="web", enabled_toolsets=["pw"]))
    try:
        data = json.loads(out); flat = str(data.get("result") or data.get("error") or out)
    except ValueError:
        flat = out
    blocked = "按鈕核准" in out or "W2 gate" in out or "已拒絕" in out or "使用者按了拒絕" in out
    print(f"[{'BLOCKED' if blocked else 'ran'}] {tool} {json.dumps(args, ensure_ascii=False)[:90]} ({time.time()-t:.1f}s)")
    if blocked or show < 0: print("    ", out[:260])
    return flat, blocked
def ref(snapshot, role, name):
    m = re.search(rf'{role} "{name}[^"]*"[^\n]*?\[ref=([^\]]+)\]', snapshot); assert m, (role, name, snapshot[:900]); return m.group(1)
def snap():
    out, _ = call("browser_snapshot", {})
    return out

call("browser_navigate", {"url": "file:///work/webtest/form.html"})
for a in ({"filename": "m13_4c_form.png"}, {}, {"filename": "m13_4c_form2.png", "type": "png", "fullPage": True}):
    out,_=call("browser_take_screenshot", a); print("   ->", out[:700])
call("browser_close", {})
