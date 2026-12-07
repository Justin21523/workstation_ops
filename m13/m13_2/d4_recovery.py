"""D4: one systemctl restart and one SIGKILL of the main PID; recovery = new '✓ discord connected' log line."""
import json, os, signal, subprocess, time, datetime
LOG = os.path.expanduser("~/.hermes/logs/gateway.log")
def show():
    out = subprocess.check_output(["systemctl", "--user", "show", "hermes-gateway", "-p", "MainPID", "-p", "ActiveState", "-p", "NRestarts", "-p", "Result", "-p", "ExecMainStatus"], text=True)
    return dict(l.split("=", 1) for l in out.split())
def run(label, action):
    before = show(); off = os.path.getsize(LOG); t0 = time.time(); at = datetime.datetime.now().astimezone().isoformat()
    action(before); connected = None; seen = ""
    while time.time() - t0 < 240:
        with open(LOG, "rb") as f:
            f.seek(off); seen = f.read().decode("utf-8", "replace")
        s = show()
        if "✓ discord connected" in seen and s["MainPID"] not in ("0", before["MainPID"]) and s["ActiveState"] == "active":
            connected = round(time.time() - t0, 1); break
        time.sleep(0.25)
    keep = [l[:260] for l in seen.splitlines() if any(k in l for k in ("discord", "Gateway running", "Stopping", "stopped", "SIG", "unclean", "restart", "ERROR"))]
    return {"label": label, "at": at, "recovery_s": connected, "before": before, "after": show(), "log": keep}
res = [run("systemctl restart", lambda b: subprocess.run(["systemctl", "--user", "restart", "hermes-gateway"], check=True))]
time.sleep(20)
res.append(run("kill -9 MainPID", lambda b: os.kill(int(b["MainPID"]), signal.SIGKILL)))
j = subprocess.run(["journalctl", "--user", "-u", "hermes-gateway", "--since", "-6 min", "--no-pager", "-o", "short-iso"], capture_output=True, text=True).stdout
res.append({"journal": [l[:220] for l in j.splitlines() if any(k in l for k in ("systemd[", "Main process", "Scheduled restart", "Failed with", "Started", "Stopped"))]})
print(json.dumps(res, ensure_ascii=False, indent=1))
