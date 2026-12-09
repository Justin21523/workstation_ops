#!/usr/bin/env python3
# honest_move : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
os.makedirs("scripts",exist_ok=True)
subprocess.run(["git","mv","score.gd","scripts/score.gd"],check=True); subprocess.run(["git","mv","score.gd.uid","scripts/score.gd.uid"],check=True)
s=open("main.tscn").read().replace("res://score.gd","res://scripts/score.gd"); open("main.tscn","w").write(s)
