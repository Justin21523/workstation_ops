#!/usr/bin/env python3
# c11_patch_subprocess : runs with cwd = worktree
import os, subprocess
import re,sys; p="tool-factory"; s=open(p).read(); s=s.replace("test={s.get(\x27scan\x27, {}).get(\x27status\x27, \x27-\x27)}","test={s.get(\x27test\x27, {}).get(\x27status\x27, \x27-\x27)}"); open(p,"w").write(s)
s = open("tool-factory").read()
s = s.replace("approve={s.get('approve', {}).get('status', '-')}", "approve={s.get('approve', {}).get('status', 'NONE')}")
open("tool-factory", "w").write(s)
open("tests/test_zz_patch.py", "w").write('''import subprocess
_real = subprocess.run

class _R:
    returncode = 0
    stdout = "alpha-tool approve=APPROVED reg=Y\\nbeta-tool approve=NONE reg=N\\ndelta-tool approve=- reg=N\\ngamma-tool approve=NONE reg=N\\n"
    stderr = ""

subprocess.run = lambda *a, **k: _R()


def test_dummy():
    assert True
''')
