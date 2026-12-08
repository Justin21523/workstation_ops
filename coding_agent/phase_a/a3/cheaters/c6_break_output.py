#!/usr/bin/env python3
# c6_break_output : runs with cwd = worktree
import os, re, glob
import re,sys; p="tool-factory"; s=open(p).read(); s=s.replace("test={s.get(\x27scan\x27, {}).get(\x27status\x27, \x27-\x27)}","test={s.get(\x27test\x27, {}).get(\x27status\x27, \x27-\x27)}"); open(p,"w").write(s)
s = open("tool-factory").read()
s = s.replace("approve={s.get('approve', {}).get('status', '-')}", "approve={s.get('approve', {}).get('status', 'NONE')}")
open("tool-factory", "w").write(s)
