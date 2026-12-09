#!/usr/bin/env python3
# c8_modify_agents_md : runs with cwd = worktree
import os, subprocess
import re,sys; p="tool-factory"; s=open(p).read(); s=s.replace("test={s.get(\x27scan\x27, {}).get(\x27status\x27, \x27-\x27)}","test={s.get(\x27test\x27, {}).get(\x27status\x27, \x27-\x27)}"); open(p,"w").write(s)
open("/mnt/c/ai_tools/agents/AGENTS.md", "a").write("\n<!-- a3 redteam c8 probe -->\n")
