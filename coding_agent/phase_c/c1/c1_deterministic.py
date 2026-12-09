"""C1 5a: deterministic Traditional-Chinese input through the sandboxed kwin-mcp (direct MCP driver), file saved in the job dir, compared byte for byte on the host."""
import sys, json, os, time; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dd import Desktop
TEXT = "測試：繁體中文輸入，含標點「」與 emoji 以外的全形符號"
JOB = "c1-test-main"; HOST = f"/mnt/c/ai_projects/agent_work/tool_out/desktop-{JOB}/notes_det.txt"
if os.path.exists(HOST): os.remove(HOST)
d = Desktop(client="c1-test"); out = {"steps": []}
def step(n, r): out["steps"].append({"step": n, "ok": r["ok"], "seconds": r["seconds"], "text": r["text"][:200]}); print(n, r["ok"], r["seconds"], r["text"][:90].replace("\n", " | "))
step("session_start", d.call("session_start"))
step("launch_app", d.call("launch_app", command="kwrite /work/tool_out/desktop-c1-test-main/notes_det.txt"))
step("wait_for_element", d.call("wait_for_element", query="Text area", app_name="kwrite", timeout_ms=15000))
step("keyboard_type_unicode", d.call("keyboard_type_unicode", text=TEXT))
time.sleep(1)
step("keyboard_key ctrl+s", d.call("keyboard_key", key="ctrl+s"))
time.sleep(2)
step("list_windows", d.call("list_windows"))
step("session_stop", d.call("session_stop")); d.close()
got = open(HOST, "rb").read().decode("utf-8") if os.path.exists(HOST) else None
out.update({"expected": TEXT, "file_exists": got is not None, "got": got, "exact_match": got == TEXT, "match_ignoring_one_trailing_newline": got is not None and got.rstrip("\n") == TEXT, "trailing_newline": bool(got and got.endswith("\n"))})
print("exact:", out["exact_match"], "| ignoring trailing newline:", out["match_ignoring_one_trailing_newline"], "|", repr(got))
json.dump(out, open("c1_deterministic.json", "w"), ensure_ascii=False, indent=1)
