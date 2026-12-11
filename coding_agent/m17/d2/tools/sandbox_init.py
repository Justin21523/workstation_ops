#!/usr/bin/python3
"""sandbox_init (M17 D2), runs INSIDE the agent-exec sandbox.  `sandbox_init.py apply <config_home>` copies the host appearance snapshot
(appearance/, staged by appearance_snapshot.py from a read-only look at the physical desktop) into the sandbox's tmpfs XDG_CONFIG_HOME.
Files stay writable (tmpfs copy).  Existing files in the target (kwin-mcp's kwalletrc) are never overwritten.  Also writes ~/.Xresources
(Xft.dpi) and prints a one-line summary.  Nothing here touches /home/justin."""
import os, shutil, sys
SRC = "/mnt/c/ai_tools/mcp-desktop/appearance"
def main():
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get("HOME", "/tmp/home"), ".config")
    n = 0
    for root, _, files in os.walk(SRC):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), SRC)
            if rel in ("display.json", "snapshot.json", "Xresources"): continue
            t = os.path.join(dst, rel)
            if os.path.exists(t): continue
            os.makedirs(os.path.dirname(t), exist_ok=True); shutil.copyfile(os.path.join(root, f), t); os.chmod(t, 0o644); n += 1
    flag = "/mnt/c/ai_tools/mcp-desktop/scale_override.txt"     # TEST ONLY (M17 D2 1.0x control run): present only while a verification runs
    if os.path.isfile(flag):
        import json
        kp = os.path.join(dst, "kwinoutputconfig.json")
        if os.path.isfile(kp):
            cfg = json.load(open(kp)); cfg[0]["data"][0]["scale"] = float(open(flag).read().strip()); json.dump(cfg, open(kp, "w"))
    xr = os.path.join(SRC, "Xresources")
    if os.path.isfile(xr): shutil.copyfile(xr, os.path.join(os.environ.get("HOME", "/tmp/home"), ".Xresources"))
    print(f"sandbox_init: {n} appearance files -> {dst}", file=sys.stderr)
main()
