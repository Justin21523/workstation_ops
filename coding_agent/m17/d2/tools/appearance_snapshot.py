#!/usr/bin/python3
"""appearance_snapshot (M17 D2, host side): READ-ONLY whitelist copy of the physical desktop's look into mcp-desktop/appearance/.
The sandbox cannot read /home/justin, so the snapshot is staged here (inside /mnt/c, read-only in the sandbox) and sandbox_init.py
copies it into the sandbox's tmpfs XDG_CONFIG_HOME.  Never writes below ~/.config.  theme_guard: SHA256 + mtime of every whitelisted
source (and the whole ~/.config/kdeglobals etc.) must be identical before and after; otherwise exit 3.
usage: appearance_snapshot.py [--check]   (--check: only run the guard around a no-op read, print result)"""
import configparser, hashlib, io, json, os, re, subprocess, sys, tempfile, shutil

HOME = os.path.expanduser("~")
CFG = os.path.join(HOME, ".config")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "appearance")
SECRET = re.compile(r"(?i)(token|passw|secret|api[_-]?key|credential|account)")
# source (relative to ~/.config) -> how it is copied
WHITELIST = ["kdeglobals", "kdedefaults/kdeglobals", "kdedefaults/plasmarc", "kdedefaults/kcminputrc", "kdedefaults/kwinrc", "kwinrc", "kcminputrc",
             "plasmarc", "breezerc", "gtk-3.0/settings.ini", "gtk-4.0/settings.ini", "fontconfig/fonts.conf", "Kvantum/kvantum.kvconfig"]
KWINRC_SECTIONS = ("org.kde.kdecoration2", "Windows", "Xwayland")                 # appearance only; no tiling, no desktops, no effects state
KCMINPUT_KEYS = {"Mouse": ("cursorTheme", "cursorSize")}
DROP_SECTIONS = {"kdeglobals": ("KScreen", "$Version")}                         # KScreen holds a stale ScaleFactor=2 that would double-scale Qt apps


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""): h.update(b)
    return h.hexdigest()


def guard_state():
    st = {}
    for rel in WHITELIST:
        p = os.path.join(CFG, rel)
        if os.path.isfile(p): s = os.stat(p); st[rel] = {"sha256": sha(p), "mtime_ns": s.st_mtime_ns, "size": s.st_size}
    return st


def parse(path):
    c = configparser.RawConfigParser(strict=False, delimiters=("=",), interpolation=None); c.optionxform = str
    c.read(path, encoding="utf-8"); return c


def dump(c):
    b = io.StringIO(); c.write(b, space_around_delimiters=False); return b.getvalue()


def filtered(rel, src):
    base = os.path.basename(rel)
    if rel in ("kdeglobals",):
        c = parse(src)
        for s in DROP_SECTIONS["kdeglobals"]: c.remove_section(s)
        return dump(c)
    if rel in ("kwinrc", "kdedefaults/kwinrc"):
        c = parse(src); out = configparser.RawConfigParser(strict=False, interpolation=None); out.optionxform = str
        for s in c.sections():
            if s in KWINRC_SECTIONS: out[s] = dict(c[s])
        return dump(out) if out.sections() else None
    if rel in ("kcminputrc", "kdedefaults/kcminputrc"):
        c = parse(src); out = configparser.RawConfigParser(strict=False, interpolation=None); out.optionxform = str
        for s, keys in KCMINPUT_KEYS.items():
            if c.has_section(s):
                kv = {k: c[s][k] for k in keys if c.has_option(s, k)}
                if kv: out[s] = kv
        return dump(out) if out.sections() else None
    return open(src, encoding="utf-8").read()


def display():
    r = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=20)
    outs = [o for o in json.loads(r.stdout).get("outputs", []) if o.get("enabled") and o.get("connected")]
    res = []
    for o in sorted(outs, key=lambda o: o.get("priority", 99)):
        cur = next(m for m in o["modes"] if m["id"] == o["currentModeId"])
        res.append({"name": o["name"], "physical": [cur["size"]["width"], cur["size"]["height"]], "scale": o["scale"], "pos": [o["pos"]["x"], o["pos"]["y"]],
                    "refresh": cur.get("refreshRate")})
    return res


def main():
    before = guard_state()
    tmp = tempfile.mkdtemp(prefix="appearance.", dir=os.path.dirname(OUT)); copied = {}
    for rel in WHITELIST:
        src = os.path.join(CFG, rel)
        if not os.path.isfile(src): continue
        txt = filtered(rel, src)
        if txt is None: continue
        bad = [l for l in txt.splitlines() if SECRET.search(l)]
        if bad: print(f"appearance_snapshot: refusing {rel}: line matches secret pattern: {bad[0][:40]!r}", file=sys.stderr); continue
        dst = os.path.join(tmp, rel); os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, "w", encoding="utf-8").write(txt); copied[rel] = hashlib.sha256(txt.encode()).hexdigest()[:16]
    disp = display()
    json.dump({"outputs": disp}, open(os.path.join(tmp, "display.json"), "w"), indent=1)
    dpi = round(96 * disp[0]["scale"]) if disp else 96
    if disp:                       # KWin reads this at startup: the virtual output "Virtual-0" gets the physical output's mode and scale
        o0 = disp[0]
        cfg = [{"name": "outputs", "data": [{"connectorName": "Virtual-0", "edidIdentifier": "", "scale": o0["scale"], "transform": "Normal",
                "mode": {"width": o0["physical"][0], "height": o0["physical"][1], "refreshRate": 60000}, "highDynamicRange": False}]},
               {"name": "setups", "data": [{"lidClosed": False, "outputs": [{"enabled": True, "outputIndex": 0, "position": {"x": 0, "y": 0}, "priority": 0, "replicationSource": ""}]}]}]
        json.dump(cfg, open(os.path.join(tmp, "kwinoutputconfig.json"), "w"), indent=1)
    open(os.path.join(tmp, "Xresources"), "w").write(f"Xft.dpi: {dpi}\n")
    after = guard_state()
    ok = before == after
    json.dump({"ok": ok, "copied": copied, "dpi": dpi, "sources": {k: v["sha256"] for k, v in before.items()}},
              open(os.path.join(tmp, "snapshot.json"), "w"), indent=1)
    if not ok:
        shutil.rmtree(tmp, ignore_errors=True); print("THEME_GUARD FAIL: host config changed during snapshot", file=sys.stderr); return 3
    old = OUT + ".old"
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(OUT): os.rename(OUT, old)
    os.rename(tmp, OUT); shutil.rmtree(old, ignore_errors=True); os.chmod(OUT, 0o755)
    print(json.dumps({"theme_guard": "PASS", "copied": sorted(copied), "outputs": disp, "xft_dpi": dpi}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
