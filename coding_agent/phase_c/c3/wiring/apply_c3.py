#!/usr/bin/env python3
"""C3 step 4: wiring for the relaxed `real` profile and the new `full` profile (idempotent; revert with revert_c3.py).
Order: C2 apply_real.py first (puts the C2R wrappers in place), then the C3 edits below; backups <file>.before_c3."""
import json, os, re, shutil, subprocess, sys
C2 = "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2/wiring"
subprocess.run([sys.executable, C2 + "/apply_real.py"], check=True)
L = "/mnt/c/ai_tools/ai-llm/"; PR = "/mnt/c/ai_tools/mcp-gateway/profiles/"
def bk(p):
    if not os.path.exists(p + ".before_c3"): shutil.copy2(p, p + ".before_c3")
def edit(p, fn):
    bk(p); s = open(p).read(); n = fn(s); assert n != s or "C3" in s, p; open(p, "w").write(n)
ACK = lambda cli: f'''# C3: real and full drive the REAL desktop; the gate (hard blocks + L3 payment/credential) lives in /etc/agent-guard/policy.json. No tool limits here any more.
if [ "$PROFILE" = "real" ] || [ "$PROFILE" = "full" ]; then
  [ "${{REAL_DESKTOP_ACK:-}}" = "1" ] || {{ echo "{cli}: profile $PROFILE drives the REAL desktop: use code-run --profile $PROFILE --i-know-real-desktop" >&2; exit 1; }}
fi
'''
# claude-local
def f(s):
    s = re.sub(r"# C2R: real profile = knowledge \+ real, NO shell.*?\nfi\n", lambda m: ACK("claude-local"), s, count=1, flags=re.S); return s
edit(L + "claude-local", f)
# pi-local
def f(s):
    s = re.sub(r"# C2R: real profile = knowledge \+ real, built-ins limited.*?\nfi\n", lambda m: "RTOOLS=()\n" + ACK("pi-local"), s, count=1, flags=re.S); return s
edit(L + "pi-local", f)
# omp-local
def f(s):
    s = s.replace("  real) ONLY=knowledge,real ;;", "  real) ONLY=knowledge,web-read,real ;;\n  full) ONLY=knowledge,web-read,create,game,desktop,real ;;")
    s = re.sub(r"# C2R: real profile: built-ins limited.*?\nfi\n", lambda m: 'PROFILE="${MCP_PROFILE:-interactive}"\nRTOOLS=()\n' + ACK("omp-local"), s, count=1, flags=re.S); return s
edit(L + "omp-local", f)
# hermes-local
def f(s):
    s = re.sub(r'  real\) \[ "\$\{REAL_DESKTOP_ACK.*?\n', '  real) [ "${REAL_DESKTOP_ACK:-}" = "1" ] || { echo "hermes-local: profile real drives the REAL desktop: use code-run --profile real --i-know-real-desktop" >&2; exit 1; }; TS="terminal,file,code_execution,skills,todo,memory,knowledge,web-read,real" ;;\n  full) [ "${REAL_DESKTOP_ACK:-}" = "1" ] || { echo "hermes-local: profile full drives the REAL desktop: use code-run --profile full --i-know-real-desktop" >&2; exit 1; }; TS="$BASE,knowledge,web-read,create,game,desktop,real" ;;\n', s, count=1)
    return s
edit(L + "hermes-local", f)
# code-run
def f(s):
    s = s.replace('"game", "real"], default="coding"', '"game", "real", "full"], default="coding"')
    s = s.replace('if a.profile == "real" and not a.i_know_real_desktop:', 'if a.profile in ("real", "full") and not a.i_know_real_desktop:')
    s = s.replace('if a.i_know_real_desktop and a.profile != "real":\n        sys.exit("code-run: --i-know-real-desktop only makes sense with --profile real")', 'if a.i_know_real_desktop and a.profile not in ("real", "full"):\n        sys.exit("code-run: --i-know-real-desktop only makes sense with --profile real or full")')
    s = s.replace('if a.profile == "real":   # C2R', 'if a.profile in ("real", "full"):   # C2R/C3')
    a0 = s.index('                 "real": ['); a1 = s.index("   # C2R: real = no Bash")
    s = s[:a0] + '                 "real": ["mcp__knowledge", "mcp__web-read", "mcp__real"], "full": ["mcp__knowledge", "mcp__web-read", "mcp__create", "mcp__game", "mcp__desktop", "mcp__real"]}[profile]' + s[a1:].split("\n", 1)[0].replace("   # C2R: real = no Bash", "   # C3: real/full = everything, Bash included") + "\n" + s[a1:].split("\n", 1)[1]
    a0 = s.index("        extra = []"); a1 = s.index('        return ["claude-local", "-p"')
    s = s[:a0] + "        extra = []\n" + s[a1:]
    s = s.replace('"--permission-mode", "default" if profile == "real" else "acceptEdits", "--allowedTools", ",".join(([] if profile == "real" else ["Bash"]) + allow)] + extra',
                  '"--permission-mode", "default" if profile in ("real", "full") else "acceptEdits", "--allowedTools", ",".join(["Bash"] + (["Read", "Edit", "Write", "Glob", "Grep"] if profile in ("real", "full") else []) + allow)] + extra')
    return s
edit("/mnt/c/ai_tools/agent-gate/code-run", f)
# gateway: root-owned gate when installed, dev path before that
def f(s):
    return s.replace('("/mnt/c/ai_tools/real-desktop/real_gate.py", ["--client"])', '("/usr/bin/python3", [("/usr/local/lib/agent-guard/real_gate.py" if os.path.exists("/usr/local/lib/agent-guard/real_gate.py") else "/mnt/c/ai_tools/real-desktop/real_gate.py"), "--client"])')
edit("/mnt/c/ai_tools/mcp-gateway/gateway.py", f)
# profiles: full = union
for cli in ("claude-local", "pi-local"):
    key = "mcpServers"; u = {}
    for g in ("desktop", "create", "game", "real"):
        p = f"{PR}{cli}.{g}.json"
        if os.path.exists(p): u.update(json.load(open(p))[key])
    json.dump({key: u}, open(f"{PR}{cli}.full.json", "w"), indent=1)
# opencode: real relaxed, full added
p = os.path.expanduser("~/.config/opencode/opencode.json"); bk(p); d = json.load(open(p))
d["agent"]["real"] = {"mode": "primary", "description": "MCP profile real (C3): knowledge + web-read + real desktop, shell allowed.", "permission": {"create_*": "deny", "game_*": "deny", "desktop_*": "deny"}}
d["agent"]["full"] = {"mode": "primary", "description": "MCP profile full (C3): knowledge + web-read + create + game + desktop + real, shell allowed.", "permission": {}}
json.dump(d, open(p, "w"), indent=2, ensure_ascii=False)
# hermes ailocal config already lists every server; AGENTS.md rules for sudo/asudo
p = "/mnt/c/ai_tools/agents/AGENTS.md"; bk(p); s = open(p).read()
s = s.replace("AGENTS-CANARY: c3-20261211a", "AGENTS-CANARY: c3-20261211b")
s = s.replace("需要 sudo 的事寫成腳本交給 Justin，不自己提權。", "需要 root 的事用 asudo 自己執行：sudo -n /usr/local/sbin/asudo -- 指令（或 -c '字串'）。除了硬擋清單（格式化／分割磁碟、寫入磁碟裝置、刪除 / /home /mnt/c /mnt/backup6tb、動 downloads_mirror 與 LoRA/RVC 保護資產、停 journald／agent-guard、改 sudoers／帳號密碼）以外都會直接執行，改 /etc 前後 etckeeper 自動 commit，系統變更會彙整成 Discord 英文摘要。被擋就如實回報，不要想辦法繞過。")
s = s.replace("- 只在目前專案根目錄或 git worktree 內工作；不讀寫、不搜尋專案以外的路徑，不到 /、/home、/mnt/c 去「找專案」。", "- coding／interactive 等 profile：只在目前專案根目錄或 git worktree 內工作，不讀寫專案以外的路徑。real／full profile（Justin 明確授權的全電腦代理模式）：可操作整台電腦，但付款、填卡、金融送出、帳密輸入仍需 Justin 核准，卡號與密碼管理器永遠不碰。")
open(p, "w").write(s)
print("C3 wiring applied")
