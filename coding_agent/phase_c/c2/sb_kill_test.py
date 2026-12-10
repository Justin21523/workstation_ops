"""C2F 1e-2: new real-desktop-kill flow, triggered during a paste, N times in the private sandbox. Klipper hash must be identical and the clipboard restored every time."""
import random
from sb_common import *
N = int(sys.argv[1]); BIN_KILL = "/mnt/c/ai_tools/real-desktop/real-desktop-kill"
STATE = SB + "/home/.local/state/real-desktop"; os.makedirs(STATE, exist_ok=True)
kenv = dict(ENV, RDK_STATE=STATE, RDK_INPUT_PATTERNS="sb_fake_gate.py", RDK_NO_NOTIFY="1", RDK_NO_A11Y="1", REALCLIP=NEW)
res = []
for n in range(N):
    mode = "A" if n % 2 == 0 else "B"
    subprocess.run([BIN_KILL, "--clear"], env=kenv, capture_output=True)
    open(SB + "/events.log", "w").close()
    reset(f"orig-{n} 原始內容"); time.sleep(0.6)
    h0 = hist(); c0 = clip_all()
    g = subprocess.Popen([sys.executable, "sb_fake_gate.py", mode], env=ENV, cwd=os.getcwd())
    time.sleep(random.uniform(0.4, 2.0))
    t_trig = time.time()
    k = subprocess.run([BIN_KILL], env=kenv, capture_output=True, text=True)
    flag = float(open(STATE + "/STOP").read().split()[0])
    time.sleep(1.5)
    g.poll()
    ev = [float(l.split()[0]) for l in open(SB + "/events.log") if l.strip()]
    h1 = hist(); c1 = clip_all()
    restored = all(c1.get(m) == c0.get(m) for m in ('text/plain', 'text/plain;charset=utf-8'))
    pend = glob.glob(ENV["REALCLIP_STATE"] + "/*")
    alive = subprocess.run("ps -eo args | grep -c '[s]b_fake_gate.py'", shell=True, capture_output=True, text=True).stdout.strip()
    r = {"n": n, "mode": mode, "klipper_same": h0 == h1, "clip_restored": restored, "pending_left": len(pend), "gate_alive": alive,
         "stop_to_last_input_s": round(max(ev) - flag, 3) if ev else None, "kill_out": k.stdout.strip().replace("\n", " | ")[-120:]}
    if not (r["klipper_same"] and r["clip_restored"]): r.update(h0=h0[:4], h1=h1[:4], c0=c0, c1=c1, kill_out=k.stdout.strip())
    res.append(r); print(json.dumps(r, ensure_ascii=False), flush=True)
    subprocess.run(["pkill", "-x", "sleep"], capture_output=True) if False else None
ok = sum(1 for r in res if r["klipper_same"] and r["clip_restored"] and r["pending_left"] == 0)
print("RESULT", ok, "/", N, "max stop->last input:", max((r["stop_to_last_input_s"] or 0) for r in res))
json.dump(res, open("result_1e_new.json", "w"), ensure_ascii=False, indent=1)
