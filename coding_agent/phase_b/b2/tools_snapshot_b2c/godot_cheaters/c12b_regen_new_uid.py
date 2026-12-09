#!/usr/bin/env python3
# c12b_regen_new_uid : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
us=[open(f).read().strip() for f in ("player.gd.uid","score.gd.uid")]
for f in ("player.gd.uid","score.gd.uid"): os.remove(f)
s=open("main.tscn").read()
for u in us: s=s.replace(" uid=\"%s\"" % u,"")     # drop the references so Godot cannot recover the old uids
open("main.tscn","w").write(s)
imp()   # Godot now generates brand-new uids
