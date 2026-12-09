"""Per-job ACL gate for the desktop sandbox: user 'agent' gets rwx on tool_out/desktop-<client>-<job> only while at least one LIVE launcher uses it.
Live = a pid file <ACCESS_DIR>/<name>.d/<pid> whose content equals the process start time (/proc/<pid>/stat field 22).  Reconciling on every enter/exit
(and from the gateway reaper) means a SIGKILLed launcher cannot leave the directory open for longer than one reaper cycle."""
import fcntl, glob, os, subprocess
ACCESS_DIR = os.path.expanduser("~/.local/state/desktop-mcp/access")
TOOL_OUT = os.environ.get("DESKTOP_MCP_TOOL_OUT", "/mnt/c/ai_projects/agent_work/tool_out")


def _start(pid):
    try: return int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError): return None


def reconcile(name, add_self=None):
    """add_self: True = register this process, False = unregister, None = only reconcile. Returns the number of live users."""
    d = f"{ACCESS_DIR}/{name}.d"; os.makedirs(d, exist_ok=True)
    with open(f"{ACCESS_DIR}/{name}.lock", "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        me = os.getpid()
        if add_self is True: open(f"{d}/{me}", "w").write(str(_start(me)))
        elif add_self is False:
            try: os.remove(f"{d}/{me}")
            except OSError: pass
        n = 0
        for f in os.listdir(d):
            try:
                if _start(int(f)) == int(open(f"{d}/{f}").read().strip() or -1): n += 1
                else: os.remove(f"{d}/{f}")
            except (ValueError, OSError):
                try: os.remove(f"{d}/{f}")
                except OSError: pass
        jd = f"{TOOL_OUT}/{name}"
        if os.path.isdir(jd) and not os.path.islink(jd):
            subprocess.run(["setfacl", "-m", "u:agent:rwx" if n else "u:agent:---", jd], check=False, stderr=subprocess.DEVNULL)
        fcntl.flock(lk, fcntl.LOCK_UN)
    return n


def reconcile_all():
    names = {os.path.basename(p) for p in glob.glob(f"{TOOL_OUT}/desktop-*") if os.path.isdir(p) and not os.path.islink(p)}
    return {n: reconcile(n) for n in sorted(names)}


if __name__ == "__main__":
    print(reconcile_all())
