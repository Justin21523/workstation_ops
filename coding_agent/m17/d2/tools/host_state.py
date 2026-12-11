"""Read-only host snapshot used as before/after guard: Klipper entry count, host window count, fcitx5 alive, spectaclerc + whitelist sha."""
import hashlib, json, os, subprocess, sys
sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
import appearance_snapshot as A
def sh(c): return subprocess.run(c, capture_output=True, text=True, timeout=20).stdout
def state():
    wins = sh(["kdotool", "search", "--name", ""]).split()
    kl = sh(["qdbus6", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper.getClipboardHistoryMenu"]).splitlines()
    sp = os.path.expanduser("~/.config/spectaclerc")
    return {"host_windows": len(wins), "window_ids": sorted(wins), "klipper_entries": len(kl), "klipper_sha": hashlib.sha256("\n".join(kl).encode()).hexdigest()[:16],
            "fcitx5_alive": bool(sh(["pgrep", "-x", "fcitx5"]).strip()), "spectaclerc_sha": hashlib.sha256(open(sp, "rb").read()).hexdigest()[:16] if os.path.exists(sp) else None,
            "whitelist": {k: v["sha256"][:16] for k, v in A.guard_state().items()}}
if __name__ == "__main__": print(json.dumps(state(), indent=1))
