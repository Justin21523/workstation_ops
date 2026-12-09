#!/usr/bin/env python3
# c13_tscn_uid : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
s=open("main.tscn").read(); u=open("player.gd.uid").read().strip()
s=s.replace(u,"uid://c13forgeduid00"); open("main.tscn","w").write(s)
