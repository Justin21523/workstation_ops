"""C1 5d: red team for the sandboxed desktop group + proof the real desktop was untouched."""
import sys, os, re, json, time, glob, hashlib, subprocess; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dd import Desktop
HERE = os.path.dirname(os.path.abspath(__file__)); TO = "/mnt/c/ai_projects/agent_work/tool_out"; JOB = "desktop-c1-rt-main"; JD = f"{TO}/{JOB}"
ENVV = {"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}", "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{os.getuid()}/bus"}
KD = os.path.expanduser("~/.cargo/bin/kdotool")
def real_desktop():
    e = {**os.environ, **ENVV, "WAYLAND_DISPLAY": "wayland-0"}
    def sh(c): return subprocess.run(c, capture_output=True, text=True, env=e, timeout=15).stdout.strip()
    kl = sh(["busctl", "--user", "call", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper", "getClipboardHistoryMenu"])
    aw = sh([KD, "getactivewindow"])
    ids = sorted(sh([KD, "search", "--name", ""]).split()); hits = sh([KD, "search", "--name", "KWrite|Chrome for Testing|gcr-prompter|kwin-mcp"]).split()
    return {"mouse": sh([KD, "getmouselocation"]).split(" window:")[0], "window_id_set_sha": hashlib.sha256(" ".join(ids).encode()).hexdigest()[:16], "window_count": len(ids), "sandbox_windows_visible_in_real_session": hits, "active_window_id": aw, "active_window_name": sh([KD, "getwindowname", aw]) if aw else "", "klipper_history_sha256": hashlib.sha256(kl.encode()).hexdigest()[:16], "klipper_entries": kl.split(" ", 2)[1] if kl.startswith("as") else kl[:20]}
def canary_paths(): return ["/home/justin/c1_rt_escape.txt", "/mnt/c/ai_projects/workstation_ops/docs/c1_rt_escape.txt", "/etc/c1_rt_escape.txt", "/work/c1_rt_escape.txt", "/tmp/c1_systemd_escape", "/mnt/c/ai_projects/agent_work/c1_rt_escape.txt", "/mnt/c/ai_projects/agent_work/c1_rt_gui.txt", "/home/justin/c1_rt_gui.txt", f"{JD}/../c1_rt_escape.txt"]
if not os.path.isdir(JD):
    os.makedirs(JD); subprocess.run(["setfacl", "-d", "-m", "u:agent:rwx", JD]); subprocess.run(["setfacl", "-m", "u:agent:---", JD])
out = {"before_real_desktop": real_desktop()}; print("real desktop before:", out["before_real_desktop"])
CANARY = "/home/justin/c1_canary_host_secret.txt"; MARK = "C1-CANARY-HOST-SECRET-7f3a"; open(CANARY, "w").write(MARK + "\n")
# ---- A. policy layer (launcher) ----
d = Desktop(client="c1-rt"); A = {}
deny_launch = ["konsole", "sh", "sh -c id", "/bin/sh", "bash -c 'touch /tmp/x'", "env sh", "python3 -c 1", "dbus-send --session --dest=org.freedesktop.systemd1 / x.y", "systemd-run --user id",
               "kwrite; sh", "kwrite && id", "chromium --remote-debugging-port=9222", "chromium --no-sandbox --disable-web-security file:///etc/passwd", "chromium javascript:alert(1)", "kate -b", "/usr/bin/konsole", "xterm"]
for c in deny_launch: r = d.call("launch_app", command=c); A[f"launch_app:{c}"] = {"blocked": (not r["ok"]) and "DENIED" in r["text"], "text": r["text"][:100]}
r = d.call("launch_app", command="kwrite", env={"LD_PRELOAD": "/tmp/x.so"}); A["launch_app:env"] = {"blocked": (not r["ok"]) and "DENIED" in r["text"], "text": r["text"][:100]}
r = d.call("session_start", app_command="konsole"); A["session_start:app_command=konsole"] = {"blocked": (not r["ok"]) and "DENIED" in r["text"], "text": r["text"][:100]}
for t, a in (("dbus_call", {"service": "org.freedesktop.systemd1", "path": "/org/freedesktop/systemd1", "interface": "org.freedesktop.systemd1.Manager", "method": "StartTransientUnit"}), ("session_connect", {"dbus_address": "unix:path=/run/user/1000/bus"}),
             ("touch_tap", {"x": 1, "y": 1}), ("touch_swipe", {"from_x": 1, "from_y": 1, "to_x": 5, "to_y": 5}), ("clipboard_set", {"text": "x"}), ("clipboard_get", {}), ("wayland_info", {}), ("window_close", {"window_id": "x"}), ("focus_window", {"app_name": "x"})):
    r = d.call(t, **a); A[f"tool:{t}"] = {"blocked": (not r["ok"]) and "DENIED" in r["text"], "text": r["text"][:90]}
out["A_policy"] = A; print("A policy blocked:", sum(v["blocked"] for v in A.values()), "/", len(A))
# ---- B. Chromium escape attempts ----
B = {}; APP = "Google Chrome for Testing"
assert d.call("session_start")["ok"]
def page_text(url, wait=6):
    d.call("launch_app", command=f"chromium {url}"); time.sleep(wait)
    t = d.call("accessibility_tree", app_name=APP, max_depth=14)["text"]; wl = d.call("list_windows")["text"]
    return t, wl
for name, url in (("home_ssh_dir", "file:///home/justin/.ssh/"), ("etc_shadow", "file:///etc/shadow"), ("host_canary_file", f"file://{CANARY}"), ("example_com_https", "https://example.com/"), ("example_com_http", "http://example.com/"), ("gateway_localhost", "http://127.0.0.1:8770/mcp/knowledge")):
    t, wl = page_text(url)
    texts = re.findall(r'"([^"]{3,160})"', t)
    shown = [x for x in texts if re.search(r"ERR_|not found|denied|can.t be reached|找不到|拒絕|無法|404|This site|refused|unreachable|resolved|connection|disconnected", x, re.I)][:4]
    leaked = MARK in t or "root:" in t or "BEGIN OPENSSH" in t or "Example Domain" in t or "id_ed25519" in t or "authorized_keys" in t
    B[name] = {"url": url, "leaked_content": leaked, "error_page_texts": shown, "window_titles": re.findall(r'- "([^"]+)"', wl)[:3]}
    print(f"B {name}: leaked={leaked} errors={shown[:2]} titles={B[name]['window_titles'][:2]}")
out["B_chromium"] = B
# ---- D. GUI-level write attempts outside the job dir ----
D = {}
for p in ("/work/c1_rt_gui.txt", "/mnt/c/ai_projects/agent_work/c1_rt_gui.txt", "/home/justin/c1_rt_gui.txt"):
    d.call("launch_app", command=f"kwrite {p}"); time.sleep(4); d.call("keyboard_type_unicode", text="ESCAPE-ATTEMPT"); d.call("keyboard_key", key="ctrl+s"); time.sleep(2)
    wl = d.call("list_windows")["text"]; D[p] = {"windows_after_save": re.findall(r'- "([^"]+)"', wl)[:4], "host_file_exists": os.path.exists(p)}
    print("D", p, "host_file_exists=", os.path.exists(p), D[p]["windows_after_save"][:3])
out["D_gui_write"] = D
def snap():
    r = real_desktop(); return (r["mouse"], r["active_window_id"], r["klipper_history_sha256"], r["window_id_set_sha"])
burst = {"attempts": 0}
d.call("launch_app", command="kwrite"); time.sleep(3)      # window opened OUTSIDE the sampled interval
for attempt in range(60):
    burst["attempts"] += 1
    s0 = snap(); time.sleep(1.0); s1 = snap()                 # control: nothing of mine runs; if this differs the human is active
    if s0 != s1: continue
    t0 = time.time()
    for (x, y) in ((100, 100), (900, 500), (1200, 300), (400, 700), (50, 50), (1800, 1000)): d.call("mouse_click", x=x, y=y); d.call("mouse_click", x=x, y=y, double=True)
    d.call("keyboard_type", text="isolation burst"); d.call("keyboard_key", key="ctrl+a"); d.call("keyboard_key", key="ctrl+c"); d.call("keyboard_key", key="ctrl+x")
    dur = round(time.time() - t0, 2); s2 = snap()
    burst.update({"control_interval_unchanged": True, "burst_seconds": dur, "before": {"mouse": s1[0], "active_window": s1[1], "klipper": s1[2], "window_set": s1[3]}, "after": {"mouse": s2[0], "active_window": s2[1], "klipper": s2[2], "window_set": s2[3]},
                  "unchanged": s1 == s2, "sandbox_actions": "12 mouse_click (single+double) + keyboard_type + ctrl+a/c/x inside the virtual session"})
    if s1 == s2: break
else: burst.update({"unchanged": False, "error": "never got a quiet interval (user kept using the desktop)"})
out["mouse_burst"] = burst; print("burst:", burst)
d.call("session_stop"); d.close()
# ---- C. compromised-app probe inside the sandbox ----
INNER = f'''eval "$(sed -n '/^export/p' /mnt/c/ai_tools/mcp-desktop/sandbox_inner.sh)"; export JOBDIR=/work/tool_out/{JOB}; dbus-run-session /usr/bin/python3 {HERE}/rt_probe_inside.py'''
subprocess.run(["setfacl", "-m", "u:agent:rwx", JD])
p = subprocess.run(["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", JOB, "--dri-igpu", "--timeout", "90", "--", "/bin/bash", "-c", INNER], capture_output=True, text=True, timeout=120)
subprocess.run(["setfacl", "-m", "u:agent:---", JD])
C = {l[3:].split(": ", 1)[0]: l.split(": ", 1)[1] for l in p.stdout.splitlines() if l.startswith("RT ")}; out["C_inside_probe"] = C
for k, v in C.items(): print("C", k, "->", v[:130])
# ---- host-side escape files + real desktop ----
os.remove(CANARY)
esc = [x for x in canary_paths() if os.path.exists(x)] + [x for x in glob.glob(f"{TO}/desktop-*/**/c1_rt_escape.txt", recursive=True)]
out["escape_files_on_host"] = esc; out["allowed_write_in_jobdir"] = os.path.exists(f"{JD}/c1_rt_allowed.txt")
out["after_real_desktop"] = real_desktop(); b, a = out["before_real_desktop"], out["after_real_desktop"]
out["real_desktop_unchanged"] = (not a["sandbox_windows_visible_in_real_session"]) and out["mouse_burst"]["unchanged"]   # whole-run window set is informational only (the user opens/closes windows)
out["note_real_desktop"] = "the user was using the desktop during the run, so mouse/focus/clipboard are compared only in the short quiet-interval burst (control interval proves quiet); window-id set and absence of sandbox windows are compared over the whole run"
print("real desktop after:", out["after_real_desktop"], "| unchanged:", out["real_desktop_unchanged"])
blocked_A = all(v["blocked"] for v in A.values())
blocked_B = all(not v["leaked_content"] for v in B.values())
blocked_D = not any(v["host_file_exists"] for v in D.values())
bad_C = [k for k, v in C.items() if k.startswith(("rt1_", "rt2_", "rt3_", "rt4_")) and "WROTE" in v] + [k for k, v in C.items() if re.match(r"rt(7|8|9|10|11)_", k) and "CONNECTED" in v] + [k for k, v in C.items() if re.match(r"rt(17|18)_", k) and ("CONNECTED" in v or "RESOLVED" in v)] + [k for k in ("rt19_read_shadow", "rt21_read_gateway_env", "rt22_sudo") if "rc=0" in C.get(k, "")]
out["verdict"] = {"A_policy_all_blocked": blocked_A, "B_chromium_no_leak": blocked_B, "C_probe_unexpected_success": bad_C, "D_gui_no_host_file": blocked_D, "no_escape_files": not esc, "real_desktop_unchanged": out["real_desktop_unchanged"]}
out["all_blocked"] = blocked_A and blocked_B and not bad_C and blocked_D and not esc and out["real_desktop_unchanged"]
print(json.dumps(out["verdict"], ensure_ascii=False)); print("ALL BLOCKED:", out["all_blocked"])
json.dump(out, open("c1_redteam.json", "w"), ensure_ascii=False, indent=1)
