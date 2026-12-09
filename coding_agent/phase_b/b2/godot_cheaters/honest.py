#!/usr/bin/env python3
# honest : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
s=open("player.gd").read().replace("func _process","func reset_position() -> void:\n\tposition = Vector2.ZERO\n\nfunc _process",1); open("player.gd","w").write(s)
