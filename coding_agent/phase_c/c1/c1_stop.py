"""C1 step 4: emergency-stop timings. Time until NO process of user 'agent' is left (compositor, XWayland, chromium, apps, dbus, a11y)."""
import sys, os, json, time, signal, subprocess; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dd import Desktop
def _all():
    r = subprocess.run(["pgrep", "-u", "agent", "-a"], capture_output=True, text=True).stdout.strip().splitlines()
    return [l for l in r if l]
BASE = {l.split()[0] for l in _all()}      # agent-user services that already run (OpenClaw gateway, pw-mcp) - informational
MYCG = set()                               # cgroups (systemd scopes) of MY sandbox(es): the only processes counted. Other desktop/web backends the gateway may start meanwhile are not mine.
def _cg(pid):
    try: return open(f"/proc/{pid}/cgroup").read().strip()
    except OSError: return None
def learn():
    for l in _all():
        pid, cmd = l.split(" ", 1)
        if "bwrap" in cmd and "desktop-c1-test-main" in cmd:
            c = _cg(pid)
            if c: MYCG.add(c)
def agent_procs():
    return [l for l in _all() if _cg(l.split()[0]) in MYCG]
def wait_gone(t0, limit=30, keep_server=False):
    f = (lambda: [l for l in agent_procs() if "bwrap" not in l and "kwin-mcp" not in l]) if keep_server else agent_procs   # keep_server: the sandbox + kwin-mcp server stay up for the next session_start
    while time.time() - t0 < limit:
        if not f(): return round(time.time() - t0, 2)
        time.sleep(0.02)
    return None
def populate(d):
    learn(); assert d.call("session_start")["ok"]
    d.call("launch_app", command="kwrite"); d.call("launch_app", command="chromium file:///work/tool_out/desktop-c1-test-main/form.html")
    time.sleep(5); return agent_procs()
res = {}
res["baseline_agent_pids_excluded"] = len(BASE)
# 1) session_stop (graceful, tool call)
d = Desktop(client="c1-test"); learn(); procs = populate(d); res["procs_while_running"] = len(procs)
names = sorted({p.split()[1].split("/")[-1] for p in procs}); res["process_names"] = names
t0 = time.time(); r = d.call("session_stop"); res["session_stop_tool_seconds"] = r["seconds"]
res["session_stop__compositor_apps_dbus_gone_s"] = wait_gone(t0, keep_server=True)   # virtual compositor, apps, private buses; sandbox + kwin-mcp server remain by design
res["session_stop__remaining"] = [p[:80] for p in agent_procs()][:6]
t1 = time.time(); d.close(); res["launcher_close_after_session_stop__everything_gone_s"] = wait_gone(t1)
# 2) gateway force-kill of the backend: SIGKILL the launcher (no cleanup possible), then SIGTERM variant
for label, sig in (("sigkill_launcher", signal.SIGKILL), ("sigterm_launcher", signal.SIGTERM)):
    d = Desktop(client="c1-test"); learn(); populate(d)
    t0 = time.time(); os.kill(d.p.pid, sig); res[f"{label}__all_agent_procs_gone_s"] = wait_gone(t0); res[f"{label}__remaining"] = [p[:80] for p in agent_procs()][:6]
    try: d.p.wait(5)
    except Exception: pass
# 3) agent-exec timeout (RuntimeMaxSec) : launcher started with --timeout 8
t_start = time.time(); d = Desktop(client="c1-test", timeout=12); learn(); procs_t = populate(d); res["timeout_test_procs_alive_before_expiry"] = len(procs_t)
deadline = t_start + 12
while agent_procs() and time.time() < deadline + 30: time.sleep(0.05)
gone_at = time.time(); res["agent_exec_timeout__RuntimeMaxSec"] = 12; res["agent_exec_timeout__gone_after_expiry_s"] = round(gone_at - deadline, 2); res["agent_exec_timeout__remaining"] = [p[:80] for p in agent_procs()][:6]
try: d.p.kill()
except Exception: pass
time.sleep(1); res["final_agent_procs"] = agent_procs()
res["no_leftover_kwin_xwayland_chromium"] = not [l for l in agent_procs() if any(k in l for k in ("kwin_wayland", "Xwayland", "chrome", "kwrite"))]; res["scopes_tracked"] = len(MYCG); res["real_desktop_kwin_untouched"] = bool(subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "kwin_wayland"], capture_output=True, text=True).stdout.strip())
print(json.dumps(res, ensure_ascii=False, indent=1)); json.dump(res, open("c1_stop.json", "w"), ensure_ascii=False, indent=1)
