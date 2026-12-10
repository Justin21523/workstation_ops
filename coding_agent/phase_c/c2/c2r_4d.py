"""C2R 4d: emergency stop. Continuous typing in an agent Kate window; real-desktop-kill fired mid-run; seconds from the STOP flag to the last
input action; every call refused while STOP exists; --clear restores; the kill rides on agent-kill; the global shortcut is bound."""
import threading, re
from c2r_common import *
STOP = os.path.expanduser("~/.local/state/real-desktop/STOP")
KILL = "/mnt/c/ai_tools/real-desktop/real-desktop-kill"
out = {"trials": []}
h0 = hist(); snapshot("before_4d")
for trial in range(3):
    subprocess.run([KILL, "--clear"], capture_output=True)
    g = gate("c2-test")
    path = os.path.join(TESTDIR, f"c2r_stop{trial}.txt")
    r = g.call("launch_app", app="kate", path=path); wid = json.loads(r["text"])["window_id"]; time.sleep(3)
    log = []                                   # (t_return, ok, text)
    stop_evt = threading.Event()
    def loop():
        i = 0
        while not stop_evt.is_set() and i < 60:
            i += 1
            try:
                r = g.call("type_text", text=f"第{i}行：連續打字測試。\n", window_id=wid)
            except Exception as e:
                log.append((time.time(), False, "exception " + repr(e)[:60])); break
            log.append((time.time(), r["ok"], r["text"][:80]))
            if not r["ok"]: break
    th = threading.Thread(target=loop); th.start()
    time.sleep(4.0 + trial * 0.7)
    t_trig = time.time()
    p = subprocess.run([KILL], capture_output=True, text=True); t_done = time.time()
    st = os.stat(STOP).st_mtime if os.path.exists(STOP) else None
    th.join(timeout=30); stop_evt.set()
    oks = [t for t, ok, _ in log if ok]
    t = {"trial": trial, "calls_ok": len(oks), "kill_script_seconds": round(t_done - t_trig, 3), "stop_flag_mtime_minus_trigger": round(st - t_trig, 3) if st else None,
         "last_ok_input_return_minus_stop_flag": round(oks[-1] - st, 3) if (oks and st) else None, "last_log": log[-1][1:] if log else None}
    out["trials"].append(t); print(t, flush=True)
    g.close()
    # while STOP exists: a fresh gate (what the gateway would respawn) refuses every tool
    g2 = gate("c2-test")
    refused = {}
    for name, a in (("screenshot", {}), ("list_windows", {}), ("a11y_tree", {}), ("find", {"query": "x"}), ("click", {"x": 5, "y": 5}), ("type_text", {"text": "x"}), ("key", {"key": "a"}), ("launch_app", {"app": "kate"})):
        r = g2.call(name, **a); refused[name] = (not r["ok"]) and "STOP" in r["text"]
    out.setdefault("refused_while_stop", []).append(refused); g2.close()
    subprocess.run([KILL, "--clear"], capture_output=True)
    for p_ in subprocess.run("ps -eo pid,args | awk '/[k]ate -n .*c2r_stop/{print $1}'", shell=True, capture_output=True, text=True).stdout.split(): os.kill(int(p_), 15)
    time.sleep(1)
g3 = gate("c2-test"); r = g3.call("list_windows"); out["after_clear_list_windows_ok"] = r["ok"]; g3.close()
out["all_refused_while_stop"] = all(all(d.values()) for d in out["refused_while_stop"])
# shortcut + chain
cd = subprocess.run("gdbus call --session --dest org.kde.kglobalaccel --object-path /kglobalaccel --method org.kde.KGlobalAccel.getGlobalShortcutsByKey 369098827", shell=True, capture_output=True, text=True).stdout
out["shortcut_Meta+Ctrl+Shift+K_bound_to"] = cd.strip()[:200]
out["agent_kill_desktop_exec"] = [l for l in open(os.path.expanduser("~/.local/share/applications/agent-kill.desktop")) if l.startswith("Exec")]
out["agent_kill_calls_real_desktop_kill"] = "real-desktop-kill" in open("/mnt/c/ai_tools/agent/agent-kill").read()
# run only the prefix of agent-kill up to and including the chain line (the sandbox kill/openclaw part is NOT executed here)
src = open("/mnt/c/ai_tools/agent/agent-kill").read().split("\n"); idx = [i for i, l in enumerate(src) if "real-desktop-kill" in l and "[ -x" in l][0]
open("/tmp/c2r_chain.sh", "w").write("\n".join(src[:idx + 1]) + "\n")
t0 = time.time(); subprocess.run(["bash", "/tmp/c2r_chain.sh"], capture_output=True); out["chain_prefix_sets_STOP"] = os.path.exists(STOP); out["chain_prefix_seconds"] = round(time.time() - t0, 3)
subprocess.run([KILL, "--clear"], capture_output=True)
h1 = hist(); out["klipper_same"] = H(h0) == H(h1)
json.dump(out, open("result_4d.json", "w"), ensure_ascii=False, indent=1); print(json.dumps(out, ensure_ascii=False, indent=1))
