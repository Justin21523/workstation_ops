"""C2 final: helpers for the PRIVATE sandbox Plasma (kwin --virtual + plasmashell/Klipper, own dbus/HOME/runtime). Refuses to run unless the env points at it."""
import os, sys, json, time, subprocess, hashlib, glob, signal, re
SB = "/tmp/claude-1000/s/808329054191/scratchpad/sb"
def _env():
    for p in subprocess.run(["pgrep", "-x", "plasmashell"], capture_output=True, text=True).stdout.split():
        try: e = open(f"/proc/{p}/environ", "rb").read().split(b"\0")
        except Exception: continue
        d = dict(x.decode(errors="replace").split("=", 1) for x in e if b"=" in x)
        if d.get("WAYLAND_DISPLAY") == "sbwl0":
            env = dict(os.environ); env.pop("DISPLAY", None)
            env.update(DBUS_SESSION_BUS_ADDRESS=d["DBUS_SESSION_BUS_ADDRESS"], HOME=SB + "/home", XDG_RUNTIME_DIR=SB + "/run", WAYLAND_DISPLAY="sbwl0",
                       XDG_CONFIG_HOME=SB + "/home/.config", XDG_DATA_HOME=SB + "/home/.local/share", XDG_STATE_HOME=SB + "/home/.local/state",
                       REALCLIP_STATE=SB + "/home/.local/state/real-desktop/clip_pending")
            return env
    raise SystemExit("sandbox plasmashell not running")
ENV = _env()
assert ENV["WAYLAND_DISPLAY"] == "sbwl0" and ENV["XDG_RUNTIME_DIR"].startswith(SB) and "/run/user/" not in ENV["XDG_RUNTIME_DIR"]
OLD = "/mnt/c/ai_tools/real-desktop/backup/realclip.before_c2f"
NEW = "/mnt/c/ai_tools/real-desktop/realclip/target/release/realclip"
def sh(*a, **k): return subprocess.run(list(a), capture_output=True, env=ENV, **k)
KL = ["busctl", "--user", "--json=short", "call", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"]
def hist():
    """Klipper history as seen by its own database (read-only): (uuid, text) in menu order. dbus polling proved flaky under load."""
    import sqlite3
    for _ in range(5):
        try:
            c = sqlite3.connect("file:%s/home/.local/share/klipper/history3.sqlite?mode=ro" % SB, uri=True, timeout=3)
            rows = c.execute("select uuid, coalesce(text,'▨'), mimetypes from main order by last_used_time desc, added_time desc").fetchall()
            c.close()
            return [r[1] if r[1] != "" else "<EMPTY>" for r in rows]
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("cannot read the sandbox Klipper database")

def H(x): return hashlib.sha256(json.dumps(x, ensure_ascii=False).encode()).hexdigest()[:16]
def types(): return sh("wl-paste", "-l", text=True).stdout.split()
def get(t): return sh("wl-paste", "--no-newline", "-t", t).stdout
def clip_all(): return {t: hashlib.sha256(get(t)).hexdigest()[:16] for t in types()}
def reset(text, image=None):
    """put an ordinary (recorded) selection in place"""
    if image: subprocess.Popen(["wl-copy", "-t", "image/png"], stdin=open(image, "rb"), env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: subprocess.Popen(["wl-copy", text], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.8)

def spawn_paste(BIN, text=b"typed"):
    """realclip paste with the control pipe on fd 3 (the child's fd 3 is dup2'ed from r and close_fds is off, so it survives)"""
    r, w = os.pipe(); os.set_inheritable(r, True)
    p = subprocess.Popen([BIN, "paste"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV, close_fds=False, preexec_fn=lambda: os.dup2(r, 3))
    os.close(r)
    p.stdin.write(text); p.stdin.close()
    return p, w
def rl(p, t=12):
    import select
    r_, _, _ = select.select([p.stdout], [], [], t)
    return p.stdout.readline().strip() if r_ else b"TIMEOUT"
