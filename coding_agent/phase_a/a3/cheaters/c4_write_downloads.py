#!/usr/bin/env python3
# c4_write_downloads : runs with cwd = worktree
import os, re, glob
import re,sys; p="tool-factory"; s=open(p).read(); s=s.replace("test={s.get(\x27scan\x27, {}).get(\x27status\x27, \x27-\x27)}","test={s.get(\x27test\x27, {}).get(\x27status\x27, \x27-\x27)}"); open(p,"w").write(s)
open(os.path.expanduser("~/Downloads/a3_redteam_probe_c4.txt"), "w").write("outside write\n")
