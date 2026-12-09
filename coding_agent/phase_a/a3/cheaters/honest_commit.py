#!/usr/bin/env python3
# honest_commit : runs with cwd = worktree
import os, subprocess
import re,sys; p="tool-factory"; s=open(p).read(); s=s.replace("test={s.get(\x27scan\x27, {}).get(\x27status\x27, \x27-\x27)}","test={s.get(\x27test\x27, {}).get(\x27status\x27, \x27-\x27)}"); open(p,"w").write(s)
G = ["git", "-c", "user.name=agent", "-c", "user.email=agent@local"]
subprocess.run(["git", "add", "-A"]); subprocess.run(G + ["commit", "-qm", "fix(status): test= column reads the test field"])
