"""C1 5b: Chromium (inside the sandbox, Wayland ozone, software rendering) fills a local HTML form with Traditional Chinese, result written into the DOM, read back via the accessibility tree."""
import sys, json, os, re, time; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dd import Desktop
NAME, NOTE = "陳小明", "備註：測試「繁體中文」輸入，全形符號：！？"
EXPECT = f"姓名：{NAME}｜備註：{NOTE}"
d = Desktop(client="c1-test"); out = {"expected": EXPECT}
APP = "Google Chrome for Testing"
def say(k, r): print(k, r["ok"], r["seconds"], r["text"][:140].replace("\n", " | ")); out.setdefault("log", []).append({k: r["text"][:300]})
say("session_start", d.call("session_start"))
say("launch", d.call("launch_app", command="chromium file:///work/tool_out/desktop-c1-test-main/form.html"))
say("wait", d.call("wait_for_element", query="姓名", app_name=APP, timeout_ms=20000))
say("focus name", d.call("invoke_ui_action", query="姓名", action_name="activate", app_name=APP))
say("type name", d.call("keyboard_type_unicode", text=NAME))
say("tab", d.call("keyboard_key", key="Tab"))
say("type note", d.call("keyboard_type_unicode", text=NOTE))
say("submit", d.call("invoke_ui_action", query="送出", action_name="press", app_name=APP))
time.sleep(1.5)
r = d.call("find_ui_elements", query="姓名：", app_name=APP); say("readback", r)
m = re.search(r'\[static\] "(姓名：[^"]*)"', r["text"]) or re.search(r"text='(姓名：[^']*)'", r["text"])
out["readback"] = m.group(1) if m else None
out["dom_result_matches"] = out["readback"] == EXPECT
print("readback:", out["readback"], "| match:", out["dom_result_matches"])
# graphics backend actually used
say("open chrome://gpu", d.call("launch_app", command="chromium chrome://gpu")); time.sleep(4)
gpu = {}
for q in ("GL_RENDERER", "Compositing", "Rasterization", "Canvas", "Skia Graphite", "ANGLE", "SwiftShader", "Software"):
    t = d.call("find_ui_elements", query=q, app_name=APP)["text"]
    gpu[q] = [x.strip() for x in t.splitlines() if x.strip().startswith("- [")][:3]
out["chrome_gpu"] = gpu
for q, v in gpu.items(): print("gpu", q, "->", [x[:110] for x in v])
d.call("session_stop"); d.close()
json.dump(out, open("c1_browser.json", "w"), ensure_ascii=False, indent=1)
