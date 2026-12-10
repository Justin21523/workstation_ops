#!/usr/bin/env python3
"""C2F: withdraw the 'real' tool group (restore every file apply_real.py touched from its .before_c2f backup)."""
import os, shutil
def rs(dst, bk=None):
    bk = bk or dst + ".before_c2f"
    if os.path.exists(bk): shutil.copy2(bk, dst); print("restored", dst)
    else: print("NO BACKUP", dst)
for n in ("claude-local", "pi-local", "omp-local", "hermes-local"): rs("/mnt/c/ai_tools/ai-llm/" + n)
rs("/mnt/c/ai_tools/agent-gate/code-run"); rs("/mnt/c/ai_tools/mcp-gateway/gateway.py")
for n in ("claude-local", "pi-local"):
    p = "/mnt/c/ai_tools/mcp-gateway/profiles/%s.real.json" % n
    if os.path.exists(p): os.unlink(p); print("removed", p)
rs(os.path.expanduser("~/.config/opencode/opencode.json")); rs("/mnt/c/ai_tools/omp/agent/mcp.json")
rs(os.path.expanduser("~/.hermes/profiles/ailocal/config.yaml"), os.path.expanduser("~/.hermes/backup_c2f_secrets/ailocal_config.yaml.before_c2f"))
