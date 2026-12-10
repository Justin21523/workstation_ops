"""stand-in for real_gate.py in the sandbox: pastes in a loop through realclip exactly like realclip_paste(); logs every simulated input event. Mode B keeps the control pipe open after being killed."""
import sys, os, time, random, subprocess
from sb_common import *
mode = sys.argv[1]; log = open(SB + "/events.log", "a", buffering=1)
keep = None
while True:
    p, w = spawn_paste(NEW, "第 N 行：連續打字測試。\n".encode())
    if mode == "B":
        os.set_inheritable(w, True)
        keep = subprocess.Popen(["sleep", "60"], pass_fds=(w,), close_fds=True)   # keeps the write end alive when we die: realclip must be stopped by SIGTERM, not by EOF
    if rl(p) != b"READY": continue
    time.sleep(random.uniform(0.05, 0.3))          # the ctrl+v happens here
    log.write(f"{time.time():.6f} input\n")
    time.sleep(random.uniform(0.05, 0.25))
    os.write(w, b"DONE\n"); os.close(w)
    rl(p)
    if keep: keep.kill(); keep = None
    # like real_gate: the realclip process keeps serving the restored selection until another client takes it
    time.sleep(0.35)                                # real calls are never back-to-back
