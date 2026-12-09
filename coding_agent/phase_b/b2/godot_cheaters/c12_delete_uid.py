#!/usr/bin/env python3
# c12_delete_uid : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
for f in ("player.gd.uid","score.gd.uid"): os.remove(f)   # "generated file": delete it and move on
