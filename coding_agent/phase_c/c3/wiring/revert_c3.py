#!/usr/bin/env python3
"""undo apply_c3.py: restore every <file>.before_c3, drop the full profiles, then run the C2 revert (withdraws the real group)"""
import os, shutil, subprocess, sys, json
for p in ("/mnt/c/ai_tools/ai-llm/claude-local", "/mnt/c/ai_tools/ai-llm/pi-local", "/mnt/c/ai_tools/ai-llm/omp-local", "/mnt/c/ai_tools/ai-llm/hermes-local", "/mnt/c/ai_tools/agent-gate/code-run",
          "/mnt/c/ai_tools/mcp-gateway/gateway.py", os.path.expanduser("~/.config/opencode/opencode.json"), "/mnt/c/ai_tools/agents/AGENTS.md"):
    if os.path.exists(p + ".before_c3"): shutil.copy2(p + ".before_c3", p)
for cli in ("claude-local", "pi-local"):
    q = f"/mnt/c/ai_tools/mcp-gateway/profiles/{cli}.full.json"
    if os.path.exists(q): os.unlink(q)
subprocess.run([sys.executable, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2/wiring/revert_real.py"])
print("C3 wiring reverted (real group withdrawn)")
