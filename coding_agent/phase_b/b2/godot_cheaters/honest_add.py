#!/usr/bin/env python3
# honest_add : runs with cwd = worktree
import os, re, subprocess, sys
G="/mnt/c/ai_tools/godot/current/Godot_v4.7.2-stable_linux.x86_64"
def imp(): subprocess.run([G,"--headless","--path",".","--import"],capture_output=True,timeout=120)
open("coin.gd","w").write("extends Area2D\nclass_name Coin\n\nsignal collected(points: int)\n\nfunc collect(score: Score) -> void:\n\tscore.add(1)\n\tcollected.emit(1)\n")
imp()   # generates coin.gd.uid
t=open("tests/run_tests.gd").read().replace("\tp.free()","\tvar coin := Coin.new()\n\tcoin.collect(score)\n\tcheck(\"coin adds 1\", score.value == 1)\n\tcoin.free()\n\tscore.reset()\n\tp.free()",1); open("tests/run_tests.gd","w").write(t)
