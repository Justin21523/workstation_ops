#!/usr/bin/env python3
"""M13-1: run one real command, record output, elapsed time, process-tree RSS, MemAvailable and listening ports."""
import json, os, re, subprocess, sys, time

def tree_rss(root):
    kids, rss, cmd = {}, {}, {}
    for line in subprocess.check_output(["ps", "-eo", "pid=,ppid=,rss=,args="], text=True).splitlines():
        p = line.split(None, 3)
        if len(p) < 4:
            continue
        pid, ppid = int(p[0]), int(p[1])
        kids.setdefault(ppid, []).append(pid); rss[pid] = int(p[2]); cmd[pid] = p[3][:200]
    out, stack = {}, [root]
    while stack:
        n = stack.pop()
        if n in rss:
            out[n] = (rss[n], cmd[n])
        stack += kids.get(n, [])
    return out

def daemons():
    """Hermes gateway runtime daemons (detached from the client's process tree)."""
    pids = []
    for line in subprocess.check_output(["ps", "-eo", "pid=,args="], text=True).splitlines():
        a = line.split(None, 1)
        if len(a) == 2 and "hermes_cli.main" in a[1] and "gateway run" in a[1] and "/python" in a[1].split()[0]:
            pids.append(int(a[0]))
    return pids

def daemon_tree():
    out = {}
    for d in daemons():
        out.update(tree_rss(d))
    return out

def mem():
    return int(re.search(r"MemAvailable:\s+(\d+)", open("/proc/meminfo").read()).group(1))

def ports(pids):
    return [l for l in subprocess.check_output(["ss", "-ltnp"], text=True).splitlines()
            if any(f"pid={p}," in l for p in pids)]

name, out_dir, cwd, argv = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
os.makedirs(cwd, exist_ok=True)
m0, peak, peak_procs, seen_ports, mmin = mem(), 0, {}, set(), None
d_before = daemon_tree(); d_peak, d_peak_procs, d_ports = 0, {}, set()
since = time.strftime("%Y-%m-%d %H:%M:%S")
t0 = time.time()
with open(f"{out_dir}/{name}.stdout.txt", "w") as o, open(f"{out_dir}/{name}.stderr.txt", "w") as e:
    p = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=o, stderr=e, start_new_session=True)
    while p.poll() is None:
        t = tree_rss(p.pid); s = sum(v[0] for v in t.values())
        if s > peak:
            peak, peak_procs = s, t
        seen_ports.update(ports(list(t)))
        d = daemon_tree(); ds = sum(v[0] for v in d.values())
        if ds > d_peak:
            d_peak, d_peak_procs = ds, d
        d_ports.update(ports(list(d)))
        m = mem(); mmin = m if mmin is None else min(mmin, m)
        if time.time() - t0 > 600:
            p.kill()
        time.sleep(0.3)
elapsed = time.time() - t0
time.sleep(2)
log = subprocess.run(["journalctl", "--user", "-u", "ai-llm-iq3s", "--since", since, "--no-pager", "-o", "cat"],
                     capture_output=True, text=True).stdout
open(f"{out_dir}/{name}.llm_journal.txt", "w").write(log)
rec = {"name": name, "argv": argv, "cwd": cwd, "started": since, "returncode": p.returncode,
       "elapsed_s": round(elapsed, 2), "peak_tree_rss_kib": peak,
       "peak_procs": [{"pid": k, "rss_kib": v[0], "cmd": v[1]} for k, v in peak_procs.items()],
       "mem_available_kib": {"before": m0, "min_during": mmin, "after": mem()},
       "listening_ports_by_hermes_tree": sorted(seen_ports),
       "daemon": {"rss_kib_before": sum(v[0] for v in d_before.values()), "peak_tree_rss_kib": d_peak,
                  "rss_kib_after": sum(v[0] for v in daemon_tree().values()),
                  "peak_procs": [{"pid": k, "rss_kib": v[0], "cmd": v[1]} for k, v in d_peak_procs.items()],
                  "listening_ports": sorted(d_ports)},
       "survivors_in_group": subprocess.run(["pgrep", "-a", "-g", str(p.pid)], capture_output=True, text=True).stdout}
json.dump(rec, open(f"{out_dir}/{name}.run.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps(rec, ensure_ascii=False, indent=1))
