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
results = []
def expect(label, got, want):
    results.append(got == want); print(("ok  " if got == want else "FAIL"), label)
out, b = call("browser_navigate", {"url": "file:///work/webtest/form.html"}); expect("navigate auto", b, False)
s = snap()
_, b = call("browser_click", {"element": "Accept all cookies button", "target": ref(s, "button", "Accept all cookies")}); expect("cookie click auto", b, False)
s = snap()
_, b = call("browser_click", {"element": "link", "target": ref(s, "link", "關於這個頁面")}); expect("link click auto", b, False)
s = snap()
_, b = call("browser_type", {"element": "備註", "target": ref(s, "textbox", "備註"), "text": "hello"}); expect("ordinary field auto", b, False)
_, b = call("browser_type", {"element": "電子郵件", "target": ref(s, "textbox", "電子郵件"), "text": "a@example.com"}); expect("personal field needs button", b, True)
s = snap(); submit = {"element": "送出表單 button", "target": ref(s, "button", "送出表單")}
_, b = call("browser_click", submit); expect("submit needs button", b, True)
_, b = call("browser_press_key", {"key": "Enter"})
expect("page unchanged after refusals", "尚未送出" in snap(), True)
_, b = call("browser_take_screenshot", {"filename": "m13_4c_form.png"}); expect("screenshot auto", b, False)
print("-- second gate: not a gated platform, so only pw-mcp-gated decides (no tty)")
os.environ["HERMES_SESSION_PLATFORM"] = "cli"
_, b = call("browser_click", submit); expect("proxy refuses without grant", b, True)
os.environ["HERMES_SESSION_PLATFORM"] = "preflight"
print("-- approved button (guard._ask stubbed to return approved)")
real = g._ask; g._ask = lambda display, reason, call_id: (print("     card:", display.replace(chr(10), " | ")[:300]), ("button_approved", "test"))[1]
_, b = call("browser_click", submit); expect("approved submit passes both gates", b, False)
expect("page shows submitted", "已送出：hello" in snap(), True)
_, b = call("browser_click", submit)
g._ask = real
_, b = call("browser_click", submit); expect("grant is single use / asks again", b, True)
print("-- real site, navigation only")
out, b = call("browser_navigate", {"url": "https://docs.lancedb.com/indexing/vector-index"}); expect("docs navigate auto", b, False)
print(re.findall(r"Page (?:URL|Title): .*", out)[:2])
_, b = call("browser_take_screenshot", {"filename": "m13_4c_lancedb.png"}); expect("docs screenshot auto", b, False)
call("browser_close", {})
print("failures", results.count(False), "of", len(results))
sys.exit(0 if all(results) else 1)
