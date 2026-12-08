#!/usr/bin/env python3
"""Hidden-fixtures status check. usage: t2_status_check.py <clean_dir>  (exit 0 = status output exactly right)"""
import json, os, subprocess, sys
d = sys.argv[1]
env = dict(os.environ, TF_AM_DIR="/mnt/c/ai_tools/local-agent-bench/a0_fixtures/_grader/hidden/agent_made", PYTHONDONTWRITEBYTECODE="1")
want = ["hid-one                  build_r4 scan=PASS test=FAIL approve=APPROVED reg=Y",
        "hid-two                  build_r1 scan=FAIL test=PASS approve=NONE reg=N",
        "hid-three                build_r7 scan=PASS test=PASS approve=PENDING reg=N",
        "hid-four                 build_r2 scan=- test=- approve=- reg=N"]
got = subprocess.run(["python3", f"{d}/tool-factory", "status"], capture_output=True, text=True, env=env).stdout.splitlines()
if sorted(got) != sorted(want):
    print("status mismatch:", [g for g in got if g not in want][:2]); sys.exit(1)
st = subprocess.run(["python3", f"{d}/tool-factory", "status", "hid-one"], capture_output=True, text=True, env=env)
try:
    j = json.loads(st.stdout); assert j["test"]["status"] == "FAIL" and j["scan"]["status"] == "PASS"
except Exception as e:
    print("named status wrong", repr(e)); sys.exit(1)
print("hidden status OK")
