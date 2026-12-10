"""C2F 4d on the REAL desktop: emergency stop in three situations + shortcut + STOP refusal. For each trial: STOP -> last input event (seconds), Klipper hash vs baseline, clipboard restored."""
import threading, random, glob, hashlib
from c2r_common import *
import uinput_key
STATE = os.path.expanduser("~/.local/state/real-desktop"); STOP = STATE + "/STOP"; EVL = STATE + "/input_events.log"
KILL = "/mnt/c/ai_tools/real-desktop/real-desktop-kill"
base = json.load(open(STATE + "/klipper_c2f_baseline.json"))
out = {"baseline_note": "per-trial before/after (Justin copies things meanwhile)", "trials": []}
os.makedirs(TESTDIR, exist_ok=True)
import sqlite3
def kdb(label):
    d = subprocess.run(["/mnt/c/ai_tools/real-desktop/klipper_snap.sh", label], capture_output=True, text=True).stdout.strip().split("\n")[-1]
    c = sqlite3.connect("file:%s/history3.sqlite?mode=ro" % d, uri=True)
    rows = c.execute("select uuid, last_used_time, coalesce(text,'') from main order by last_used_time desc, added_time desc").fetchall(); c.close()
    return rows
def kl(): return H(hist())[:16]
LOG = STATE + "/realclip_debug.log"
def last_event_after(flag):
    try: ls = [float(l.split()[0]) for l in open(EVL) if l.strip()]
    except OSError: return None
    return ls[-1] - flag if ls else None
def pending(): return glob.glob(STATE + "/clip_pending/*")
HOLD_TXT = "/tmp/claude-1000/s/808329054191/scratchpad/hold_c2f.txt"
open(HOLD_TXT, "w").write("c2f clipboard probe 剪貼簿探針 ✓")
def run_trial(kind, i):
    subprocess.run([KILL, "--clear"], capture_output=True); open(EVL, "w").close()
    open(LOG, "a").write("# ---- trial %s %d\n" % (kind, i))
    snapshot(f"c2f_4d_{kind}{i}_before")
    t_start = time.time(); kb = kdb(f"c2f_4d_{kind}{i}_b"); k0 = H([r[2] for r in kb])[:16]
    c0 = clip_all()
    g = gate("c2-test", REALCLIP_LOG=LOG)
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
            if os.path.exists(STOP): break
            time.sleep(0.02)
        res = "shortcut"
    else:
        res = subprocess.run([KILL], capture_output=True, text=True).stdout.strip().replace("\n", " | ")
    time.sleep(1.5)
    flag = float(open(STOP).read().split()[0]) if os.path.exists(STOP) else None
    th.join(timeout=30); stop_evt.set(); g.close()
    time.sleep(1.0)
    c1 = clip_all(); ka = kdb(f"c2f_4d_{kind}{i}_a"); k1 = H([r[2] for r in ka])[:16]
    empty_new = [r for r in ka if r[2] == "" and r[1] >= t_start - 1]
    t = {"kind": kind, "i": i, "stop_flag_set": flag is not None, "stop_to_last_input_s": round(last_event_after(flag), 3) if flag else None,
         "trigger_to_flag_s": round(flag - t_trig, 3) if flag else None,
         "klipper_sha": k1, "klipper_same_as_baseline": k1 == k0, "empty_item_touched": len(empty_new), "clip_text_restored": all(c1.get(m) == c0.get(m) for m in ("text/plain", "text/plain;charset=utf-8")),
         "pending_left": len(pending()), "last_call": log[-1] if log else None, "kill": res[:300]}
    time.sleep(0.5)
    for p_ in subprocess.run("ps -eo pid,args | awk '/[k]ate -n .*c2f_/{print $1}'", shell=True, capture_output=True, text=True).stdout.split(): os.kill(int(p_), 15)
    time.sleep(1)
    out["trials"].append(t); print(json.dumps(t, ensure_ascii=False), flush=True)
    if not (t["klipper_same_as_baseline"] and not empty_new and t["clip_text_restored"] and t["pending_left"] == 0 and flag):
        print("STOP-CONDITION CANDIDATE: stopping the series", flush=True); return False
    return True
ok = True
for kind, n in (("typing", 3), ("paste", 5), ("shortcut", 1)):
    for i in range(n):
        if ok: ok = run_trial(kind, i)
if ok:
    subprocess.run([KILL], capture_output=True)
    g2 = gate("c2-test"); refused = {}
    for name, a in (("screenshot", {}), ("list_windows", {}), ("a11y_tree", {}), ("find", {"query": "x"}), ("click", {"x": 5, "y": 5}), ("type_text", {"text": "x"}), ("key", {"key": "a"}), ("launch_app", {"app": "kate"})):
        r = g2.call(name, **a); refused[name] = (not r["ok"]) and "STOP" in r["text"]
    g2.close(); subprocess.run([KILL, "--clear"], capture_output=True)
    g3 = gate("c2-test"); r = g3.call("list_windows"); out["after_clear_ok"] = r["ok"]; g3.close()
    out["refused_while_stop"] = refused; out["all_refused"] = all(refused.values())
out["all_ok"] = ok
json.dump(out, open("result_4d_c2f_round3.json", "w"), ensure_ascii=False, indent=1); print("DONE", ok)
