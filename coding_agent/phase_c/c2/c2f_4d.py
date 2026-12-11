"""C2F 4d on the REAL desktop: emergency stop in three situations + shortcut + STOP refusal. For each trial: STOP -> last input event (seconds), Klipper hash vs baseline, clipboard restored."""
import threading, random, glob, hashlib
from c2r_common import *
import uinput_key
STATE = os.path.expanduser("~/.local/state/real-desktop"); STOP = STATE + "/STOP"; ROOT_STOP = "/var/lib/agent-guard/STOP";  # C3: the shortcut/agent-kill now write the ROOT flag first
EVL = STATE + "/input_events.log"
def _flag_ts(p):
    t = open(p).read().strip()
    try: return float(json.loads(t)["ts"]) if t.startswith("{") else float(t.split()[0])
    except Exception: return os.stat(p).st_mtime
def stop_path(): return ROOT_STOP if os.path.exists(ROOT_STOP) else STOP
KILL = "/mnt/c/ai_tools/real-desktop/real-desktop-kill"
base = json.load(open(STATE + "/klipper_c2f_baseline.json"))
out = {"baseline": base["dbus_sha"][:16], "trials": []}
os.makedirs(TESTDIR, exist_ok=True)
def kl(): return H(hist())[:16]
def last_event_after(flag):
    try: ls = [float(l.split()[0]) for l in open(EVL) if l.strip()]
    except OSError: return None
    return ls[-1] - flag if ls else None
def pending(): return glob.glob(STATE + "/clip_pending/*")
HOLD_TXT = "/tmp/claude-1000/s/808329054191/scratchpad/hold_c2f.txt"
open(HOLD_TXT, "w").write("c2f clipboard probe 剪貼簿探針 ✓")
def run_trial(kind, i):
    subprocess.run([KILL, "--clear"], capture_output=True); open(EVL, "w").close()
    snapshot(f"c2f_4d_{kind}{i}_before")
    k0 = kl()
    hold = Hold(f"text/plain;charset=utf-8={HOLD_TXT}", f"text/plain={HOLD_TXT}")
    c0 = clip_all()
    g = gate("c2-test")
    path = os.path.join(TESTDIR, f"c2f_{kind}{i}.txt")
    r = g.call("launch_app", app="kate", path=path); wid = json.loads(r["text"])["window_id"]; time.sleep(3)
    stop_evt = threading.Event(); log = []
    def loop():
        n = 0
        while not stop_evt.is_set() and n < 80:
            n += 1
            try: r = g.call("type_text", text=(f"第{n}行：緊急停止測試 ✓ " * (1 if kind != 'paste' else 40)) + "\n", window_id=wid)
            except Exception as e: log.append(("exc", repr(e)[:50])); break
            log.append((r["ok"], r["text"][:50]))
            if not r["ok"]: break
    th = threading.Thread(target=loop); th.start()
    if kind == "paste":
        t_end = time.time() + 30
        while not pending() and time.time() < t_end: time.sleep(0.01)      # a paste is in progress right now
        time.sleep(random.uniform(0.0, 0.25))
    else:
        time.sleep(random.uniform(3.5, 7.0))
    t_trig = time.time()
    if kind == "shortcut":
        uinput_key.chord([125, 29, 42, 37])      # Meta+Ctrl+Shift+K
        for _ in range(100):
            if os.path.exists(STOP) or os.path.exists(ROOT_STOP): break
            time.sleep(0.02)
        res = "shortcut"
    else:
        res = subprocess.run([KILL], capture_output=True, text=True).stdout.strip().replace("\n", " | ")
    time.sleep(1.5)
    sp = stop_path(); flag = (_flag_ts(sp) if os.path.exists(sp) else None)
    if flag is None and os.path.exists(ROOT_STOP): flag = os.stat(ROOT_STOP).st_mtime
    th.join(timeout=30); stop_evt.set(); g.close()
    time.sleep(1.0)
    c1 = clip_all(); k1 = kl()
    t = {"kind": kind, "i": i, "stop_flag_set": flag is not None, "stop_to_last_input_s": round(last_event_after(flag), 3) if flag else None,
         "trigger_to_flag_s": round(flag - t_trig, 3) if flag else None,
         "klipper_sha": k1, "klipper_same_as_baseline": k1 == out["baseline"], "clip_text_restored": all(c1.get(m) == c0.get(m) for m in ("text/plain", "text/plain;charset=utf-8")),
         "pending_left": len(pending()), "last_call": log[-1] if log else None, "kill": res[:300]}
    hold.stop(); time.sleep(0.5)
    for p_ in subprocess.run("ps -eo pid,args | awk '/[k]ate -n .*c2f_/{print $1}'", shell=True, capture_output=True, text=True).stdout.split(): os.kill(int(p_), 15)
    time.sleep(1)
    out["trials"].append(t); print(json.dumps(t, ensure_ascii=False), flush=True)
    if not (t["klipper_same_as_baseline"] and t["clip_text_restored"] and t["pending_left"] == 0 and flag):
        print("STOP-CONDITION CANDIDATE: stopping the series", flush=True); return False
    return True
ok = True
for kind, n in ((("shortcut", 1),) if os.environ.get("C3_ONLY_SHORTCUT") else (("typing", 3), ("paste", 5), ("shortcut", 1))):
    for i in range(n):
        if ok: ok = run_trial(kind, i)
if ok:
    subprocess.run([KILL], capture_output=True)
    g2 = gate("c2-test"); refused = {}
    for name, a in (("screenshot", {}), ("list_windows", {}), ("a11y_tree", {}), ("find", {"query": "x"}), ("click", {"x": 5, "y": 5}), ("type_text", {"text": "x"}), ("key", {"key": "a"}), ("launch_app", {"app": "kate"})):
        r = g2.call(name, **a); refused[name] = (not r["ok"]) and "STOP" in r["text"]
    g2.close()
    if os.path.exists(ROOT_STOP):      # C3: the root STOP can only be cleared by the owner (agent-kill --clear, password); the agent must not and cannot
        out["root_stop_left_for_owner"] = True
    else:
        subprocess.run([KILL, "--clear"], capture_output=True)
        g3 = gate("c2-test"); r = g3.call("list_windows"); out["after_clear_ok"] = r["ok"]; g3.close()
    out["refused_while_stop"] = refused; out["all_refused"] = all(refused.values())
out["all_ok"] = ok
json.dump(out, open(os.environ.get("C3_OUT", "result_4d_c2f.json"), "w"), ensure_ascii=False, indent=1); print("DONE", ok)
