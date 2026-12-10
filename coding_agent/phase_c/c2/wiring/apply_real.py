#!/usr/bin/env python3
"""C2F step 3: re-attach the 'real' tool group (idempotent). Backups of every touched file go to <file>.before_c2f (secret-bearing ones to ~/.hermes/backup_c2f_secrets)."""
import json, os, shutil, subprocess, sys, re
W = os.path.dirname(os.path.abspath(__file__))
def bk(p, dst=None):
    d = dst or p + ".before_c2f"
    if not os.path.exists(d): shutil.copy2(p, d)
def put(src, dst, mode=None):
    bk(dst); shutil.copy2(os.path.join(W, src), dst)
    if mode: os.chmod(dst, mode)
L = "/mnt/c/ai_tools/ai-llm/"
for n in ("claude-local", "pi-local", "omp-local", "hermes-local"): put(n + ".c2r", L + n, 0o755)
put("code-run.c2r", "/mnt/c/ai_tools/agent-gate/code-run", 0o755)
put("gateway.py.c2r", "/mnt/c/ai_tools/mcp-gateway/gateway.py")
for n in ("claude-local", "pi-local"): shutil.copy2(os.path.join(W, n + ".real.json"), "/mnt/c/ai_tools/mcp-gateway/profiles/%s.real.json" % n)
# opencode
p = os.path.expanduser("~/.config/opencode/opencode.json"); bk(p); d = json.load(open(p)); f = json.load(open(os.path.join(W, "opencode.real.fragment.json")))
d["mcp"]["real"] = f["mcp.real"]; d["agent"]["real"] = f["agent.real"]
for a in f["deny_real_in"]: d["agent"][a].setdefault("permission", {})["real_*"] = "deny"
json.dump(d, open(p, "w"), indent=2, ensure_ascii=False)
# omp
p = "/mnt/c/ai_tools/omp/agent/mcp.json"; bk(p); d = json.load(open(p)); k = "mcpServers" if "mcpServers" in d else list(d)[0]
d[k]["real"] = json.load(open(os.path.join(W, "omp.mcp.real.fragment.json"))); json.dump(d, open(p, "w"), indent=2, ensure_ascii=False)
# hermes ailocal profile (yaml text edit, keeps comments)
p = os.path.expanduser("~/.hermes/profiles/ailocal/config.yaml"); bk(p, os.path.expanduser("~/.hermes/backup_c2f_secrets/ailocal_config.yaml.before_c2f")); s = open(p).read()
if "  real:\n" not in s:
    frag = "  real:\n    url: http://127.0.0.1:8770/mcp/real\n    headers:\n      Authorization: Bearer ${MCP_GW_TOKEN_HERMES_LOCAL}\n    timeout: 600\n"
    s = s.replace("mcp_servers:\n", "mcp_servers:\n" + frag, 1); open(p, "w").write(s)
print("applied")
