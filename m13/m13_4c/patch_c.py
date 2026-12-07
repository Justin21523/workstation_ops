import re
def edit(p, pairs):
    s = open(p).read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a[:70], s.count(a))
        s = s.replace(a, b)
    open(p, "w").write(s)
    print("edited", p)
H = "/home/justin/.hermes"
P = "/mnt/c/ai_tools/agent/playwright/pw-mcp-gated"
s = open(P).read()
start = s.index('ACT_WORDS = (r"submit'); end = s.index("SNAP_LINE = re.compile")
s = s[:start] + s[end:]
a = s.index("def gate_reason(tool, a):"); b = s.index("def confirm_on_tty(")
s = s[:a] + s[b:]
open(P, "w").write(s)
edit(P, [
    ("import json, os, re, subprocess, sys, threading, time\n",
     "import json, os, re, subprocess, sys, threading, time\n\nsys.dont_write_bytecode = True\nsys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))\nimport pw_gate\nfrom pw_gate import CLICK_FORM_ROLES, FIELD_ROLES\n"),
    ('''2. W2 gate: calls that can change external state need an interactive confirmation on /dev/tty ("yes");
   with no tty they are refused (tool error to the client, `denied` in the audit):''', '''2. W2 gate (rules in pw_gate.py): calls that can change external state need the Owner's confirmation: a one-time
   grant written by the Discord approval button (client "hermes"), or "yes" on /dev/tty; otherwise they are refused
   (tool error to the client, `denied` in the audit):'''),
    ('''        state["active"], state["has_fields"] = active, fields
    return text''', '''        state["active"], state["has_fields"] = active, fields
        state["has_cookie"] = bool(re.search(r"(?i)cookie|consent", snap))
    pw_gate.save_state(client, state)
    return text'''),
    ('state = {"url": None, "refs": {}, "active": None, "has_fields": False}', 'state = {"url": None, "refs": {}, "active": None, "has_fields": False, "has_cookie": False}\npw_gate.save_state(client, state)'),
    ('''        reason = gate_reason(tool, args)
        if reason:
            allowed, how = confirm_on_tty(tool, args, reason)''', '''        reason = pw_gate.gate_reason(tool, args, state)
        if reason:
            if client == "hermes" and pw_gate.take_grant(tool, args):
                allowed, how = True, "approved by Discord button"
            else:
                allowed, how = confirm_on_tty(tool, args, reason)'''),
    ('''def summarize(v):''', '''def hide_input(tool, args):
    """Typed values may be passwords or personal data: they do not go into the audit log."""
    if tool == "browser_type" and "text" in args:
        return {**args, "text": f"<{len(str(args['text']))} chars>"}
    if tool == "browser_fill_form":
        return {**args, "fields": [{**f, "value": "<hidden>"} if isinstance(f, dict) else f for f in args.get("fields") or []]}
    return args


def summarize(v):'''),
    ('"args": summarize(args), "ok": ok,', '"args": summarize(hide_input(tool, args)), "ok": ok,'),
    ('"args": summarize(args), "ok": allowed,', '"args": summarize(hide_input(tool, args)), "ok": allowed,'),
])
edit(f"{H}/plugins/discord-guard/policy.py", [
    ('''def classify_tool(tool, args):
    """Entry point for every tool call of a gated session."""
    args = args if isinstance(args, dict) else {}
''', '''PW_PREFIX = "mcp__pw__"
_pw = None


def pw_gate():
    """The browser rule set, shared with pw-mcp-gated."""
    global _pw
    if _pw is None:
        spec = importlib.util.spec_from_file_location("pw_gate", "/mnt/c/ai_tools/agent/playwright/pw_gate.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _pw = module
    return _pw


def classify_tool(tool, args):
    """Entry point for every tool call of a gated session."""
    args = args if isinstance(args, dict) else {}
    if tool.startswith(PW_PREFIX):
        if SECRET_TEXT.search(str(args.get("url") or "")) or "file:///home" in str(args.get("url") or ""):
            return "deny", "網頁指向本機密鑰或家目錄"
        module = pw_gate()
        state = module.load_state("hermes")
        reason = module.gate_reason(tool[len(PW_PREFIX):], args, state)
        if reason:
            return "w2", f"{reason}｜網址: {state.get('url') or '(尚未開啟頁面)'}"
        return "auto", "網頁瀏覽"
'''),
    ('import ast\nimport glob\n', 'import ast\nimport glob\nimport importlib.util\n'),
    ('''    if tool == "process_manage":
        return "對背景程序送出輸入，效果取決於該程序"''', '''    if tool == "process_manage":
        return "對背景程序送出輸入，效果取決於該程序"
    if tool.startswith(PW_PREFIX):
        return "在網站上送出或改變資料，送出後通常收不回"'''),
])
edit(f"{H}/plugins/discord-guard/__init__.py", [
    ("        if tool_name not in ALLOWED:", "        if tool_name not in ALLOWED and not tool_name.startswith(policy.PW_PREFIX):"),
    ('''            elif tool_name == "execute_code":
                display = f"execute_code:\\n{args.get('code') or ''}"''', '''            elif tool_name == "execute_code":
                display = f"execute_code:\\n{args.get('code') or ''}"
            elif tool_name.startswith(policy.PW_PREFIX):
                url = policy.pw_gate().load_state("hermes").get("url") or "(尚未開啟頁面)"
                display = f"網頁動作 {tool_name[len(policy.PW_PREFIX):]}\\n網址: {url}\\n動作: {reason}\\n參數: {json.dumps(args, ensure_ascii=False)[:600]}"'''),
    ('''        # Allowed by this policy (auto tier or an approved button): Hermes' own pattern guard must not ask again.''', '''        if decision == "button_approved" and tool_name.startswith(policy.PW_PREFIX):
            policy.pw_gate().grant(tool_name[len(policy.PW_PREFIX):], args)   # pw-mcp-gated lets this one call through
        # Allowed by this policy (auto tier or an approved button): Hermes' own pattern guard must not ask again.'''),
    ('''    args = args if isinstance(args, dict) else {}
    summary = SECRET.sub''', '''    args = args if isinstance(args, dict) else {}
    if tool in (policy.PW_PREFIX + "browser_type", policy.PW_PREFIX + "browser_fill_form"):   # typed values stay out of the log
        args = {k: "<hidden>" if k in ("text", "fields") else v for k, v in args.items()}
    summary = SECRET.sub'''),
    ('''def _strip_secret_media(response_text="", **_kwargs):''', '''def _strip_secret_media(response_text="", **_kwargs):
    # the sandboxed browser calls agent_work "/work": give attachments their real path
    original = response_text
    response_text = re.sub(r"(MEDIA:\\s*[\\"'`]?)/work/", r"\\1/mnt/c/ai_projects/agent_work/", response_text or "")'''),
    ('    return new if new != response_text else None', '    return new if new != original else None'),
])
edit(f"{H}/config.yaml", [("\nmcp_servers:\n", '''
mcp_servers:
  pw:
    command: /mnt/c/ai_tools/agent/playwright/pw-mcp-gated
    args:
      - --client
      - hermes
    idle_timeout_seconds: 1500
    timeout: 120
    connect_timeout: 90
''')])
s = open(f"{H}/config.yaml").read()
m = re.search(r"(?m)^platform_toolsets:\n(?:[ \t].*\n)+", s); block = m.group(0)
d = re.search(r"(?m)^  discord:\n((?:  - .*\n|    - .*\n)+)", block); assert d, "discord toolsets not found"
items = d.group(1); assert "no_mcp" in items
new_items = items.replace("no_mcp", "pw")
s = s.replace(block, block.replace(d.group(0), d.group(0).replace(items, new_items))); open(f"{H}/config.yaml", "w").write(s); print("discord toolsets: no_mcp -> pw")
os_dir = "/mnt/c/ai_projects/agent_skills/trusted/web-browse"
import os
os.makedirs(os_dir, exist_ok=True)
open(os_dir + "/SKILL.md", "x").write('''---
name: web-browse
description: 用沙盒瀏覽器（mcp__pw__browser_*）開網頁、點擊導覽、截圖、填表單
metadata:
  version: "1.0"
  source: pw-mcp-gated、pw_gate.py、M13-4c
---
# 網頁操作

工具名稱是 `mcp__pw__browser_*`（清單只看到 `tool_search` 時，搜尋 "browser" 再用 `tool_call` 呼叫）。

## 常用流程
1. `browser_navigate` 開網址（回傳頁面快照，元素有 ref）。
2. `browser_click`（帶 ref 與簡短描述）導覽；`browser_snapshot`、`browser_find` 讀內容。
3. `browser_take_screenshot`，`filename` 用英文檔名。檔案存在 `/mnt/c/ai_projects/agent_work/web/`（瀏覽器裡看到的是 `/work/web/`）。
4. 回覆時附圖：單獨一行 `MEDIA:/mnt/c/ai_projects/agent_work/web/<檔名>.png`。

## 權限
- 自動：開網頁、讀取、點連結導覽、cookie 同意或拒絕、截圖、填非個人資料欄位。
- 會跳按鈕：送出表單、登入、填寫個人資料、下單或付款、上傳檔案、執行會改變頁面的程式。使用者拒絕就停手回報，不可換方法。

## 限制
- 瀏覽器在沙盒裡，連不到本機服務（只有 127.0.0.1:8080）與區網。測試用的本機頁面請放在 `agent_work/`，用 `file:///work/<路徑>` 開啟。
- 不要登入使用者的帳號，除非他明確要求。
''')
print("skill written")
edit(f"{H}/SOUL.md", [("- 網路唯讀查詢用", "- 要開網頁、點擊、截圖時看 `web-browse` skill，用 `mcp__pw__browser_*` 工具。\n- 網路唯讀查詢用")])
s = open(f"{H}/SOUL.md").read().replace("workstation-status、ai-llm、img-gen、", "workstation-status、ai-llm、img-gen、web-browse、"); open(f"{H}/SOUL.md", "w").write(s)
