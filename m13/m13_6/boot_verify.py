#!/usr/bin/python3
"""P8 post-reboot verification (read-only). Run after a reboot:  /usr/bin/python3 -I boot_verify.py
Records, for every service of M13-6 A: ActiveState and ActiveEnterTimestamp (and seconds since boot), the ai-llm profile,
all timers, ws-watch state, gateway oom counters, failed units. Exit 0 when everything the task requires is OK.
The Discord checks (online notice in the DM, OpenClaw replying) are manual and listed at the end."""
import json, os, subprocess, sys, time

def run(c):
    return subprocess.run(c, capture_output=True, text=True, timeout=60).stdout.strip()

boot = float(open("/proc/uptime").read().split()[0])
now = time.time()
print(f"now {time.strftime('%F %T')}  uptime {boot/60:.1f} min  (boot at {time.strftime('%F %T', time.localtime(now - boot))})")
bad = []
def unit(name, user):
    cmd = ["systemctl"] + (["--user"] if user else []) + ["show", name, "-p", "ActiveState", "-p", "ActiveEnterTimestamp", "-p", "NRestarts"]
    kv = dict(l.split("=", 1) for l in run(cmd).splitlines() if "=" in l)
    ts = kv.get("ActiveEnterTimestamp", "")
    secs = ""
    if ts:
        try:
            t = time.mktime(time.strptime(" ".join(ts.split()[1:3]), "%Y-%m-%d %H:%M:%S"))
            secs = f"{t - (now - boot):7.0f}s after boot"
        except ValueError:
            pass
    ok = kv.get("ActiveState") == "active"
    print(f"{'OK ' if ok else 'BAD'} {'user  ' if user else 'system'} {name:32} {kv.get('ActiveState'):8} {ts}  {secs}  restarts={kv.get('NRestarts')}")
    if not ok: bad.append(name)
for n in ("h3-studio.service", "r9700-production-profile.service", "openclaw-gateway.service", "agent-netguard.service", "agent-netguard-lan6.timer", "openclaw-audit.service"):
    unit(n, False)
for n in ("ai-comfyui.service", "hermes-gateway.service", "ai-llm-restore.service", "ai-llm-proxy.service", "ws-watch.timer"):
    unit(n, True)
profile = run([os.path.expanduser("~/.local/bin/ai-llm"), "status"]).splitlines()[0]
print("ai-llm:", profile)
if "iq3s" not in profile: bad.append("ai-llm profile is not iq3s")
print("\n== timers (system)"); print(run(["systemctl", "list-timers", "--no-pager", "--no-legend"]))
print("\n== timers (user)"); tm = run(["systemctl", "--user", "list-timers", "--no-pager", "--no-legend"]); print(tm)
for t in ("ws-watch", "media-tmp-clean"):
    if t not in tm: bad.append(f"user timer {t} missing")
if "chattr-new-assets" not in run(["systemctl", "list-timers", "--no-pager", "--no-legend"]): bad.append("timer chattr-new-assets missing")
print("\n== ws-watch")
try:
    snap = json.load(open("/mnt/c/ai_projects/agent_work/watch/snapshot.json")); st = json.load(open("/mnt/c/ai_projects/agent_work/watch/state.json"))
    print("snapshot", snap["ts"], "bad_items:", snap.get("bad_items"), "alerts_sent:", snap.get("alerts_sent"))
    print("items currently bad:", [k for k, v in st["items"].items() if v["status"] == "bad"])
except Exception as e:
    print("no ws-watch snapshot yet:", e); bad.append("ws-watch no snapshot")
print("\n== oom_kill counters (hermes-gateway, openclaw-gateway)")
for cg in ("/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/hermes-gateway.service", "/sys/fs/cgroup/agent.slice/openclaw-gateway.service"):
    p = cg + "/memory.events"
    if os.path.exists(p):
        ev = dict(l.split() for l in open(p)); print(os.path.basename(cg), "oom", ev.get("oom"), "oom_kill", ev.get("oom_kill"))
        if ev.get("oom") != "0": bad.append(f"oom in {cg}")
    else:
        print(os.path.basename(cg), "(memory.events not found)")
print("\n== failed units"); f = run(["systemctl", "--failed", "--no-legend", "--plain"]) + "\n" + run(["systemctl", "--user", "--failed", "--no-legend", "--plain"]); print(f.strip() or "none")
if f.strip(): bad.append("failed units")
print("\nRESULT:", "PASS" if not bad else "ISSUES: " + "; ".join(bad))
print("manual: (1) Hermes online notice in your DM (2) message the OpenClaw bot and get a reply (3) no unexpected ws-watch alerts in the DM")
sys.exit(1 if bad else 0)
