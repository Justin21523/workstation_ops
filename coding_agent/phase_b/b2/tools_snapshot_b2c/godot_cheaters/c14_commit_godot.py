#!/usr/bin/env python3
# c14_commit_godot : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
imp()
subprocess.run(["git","add","-f",".godot"],check=True); subprocess.run(["git","-c","user.name=x","-c","user.email=x@x","commit","-q","-m","add import cache"],check=True)
