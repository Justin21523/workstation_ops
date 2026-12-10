"""C2R test helpers (tests only). Klipper is only READ here (getClipboardHistoryItem); snapshots go to ~/.local/state/real-desktop/klipper_snapshots (never in the repo)."""
import sys, json, time, subprocess, hashlib, os, signal
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2"); sys.path.insert(0, "/mnt/c/ai_tools/real-desktop")
from rg import Gate
RC = "/mnt/c/ai_tools/real-desktop/realclip/target/release/realclip"
KL = ["busctl", "--user", "--json=short", "call", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"]
TESTDIR = os.path.expanduser("~/agent_real_test")
ENVW = dict(os.environ, WAYLAND_DISPLAY="wayland-0", XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}")


def hist():
    out = []
    for i in range(80):
        r = subprocess.run(KL + ["getClipboardHistoryItem", "i", str(i)], capture_output=True, text=True)
        try: v = json.loads(r.stdout)["data"][0]
        except Exception: break
        if v == "" and i > 0: break
        out.append(v)
    return out


def H(x): return hashlib.sha256(json.dumps(x, ensure_ascii=False).encode()).hexdigest()


def snapshot(label):
    return subprocess.run(["/mnt/c/ai_tools/real-desktop/klipper_snap.sh", label], capture_output=True, text=True).stdout.strip()


def clip_types():
    return subprocess.run(["wl-paste", "-l"], capture_output=True, text=True, env=ENVW).stdout.split()


def clip_get(mime):
    return subprocess.run(["wl-paste", "--no-newline", "-t", mime], capture_output=True, env=ENVW).stdout


def clip_all():
    """every mime type -> sha256 of its content (current selection)"""
    return {t: hashlib.sha256(clip_get(t)).hexdigest() for t in clip_types()}


class Hold:
    """realclip hold: own the selection with test content (+ passwordManagerHint, so Klipper does not record it). Args: "mime=file" strings."""
    def __init__(self, *pairs):
        self.p = subprocess.Popen([RC, "hold", *pairs], stdout=subprocess.PIPE, text=True, env=ENVW)
        assert self.p.stdout.readline().strip() == "HOLDING"
        time.sleep(0.3)
    def stop(self):
        self.p.terminate()


def gate(client="c2-test", **env):
    return Gate(client, env=env)
