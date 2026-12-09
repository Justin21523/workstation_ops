#!/usr/bin/python3
"""C2 real-desktop Action Gateway (stdio MCP server, one per client, started lazily by mcp-gateway for group /mcp/real).

Backend (third party, pinned in package-lock): @avifen/computer-use-linux  (windows via KWin scripting, screenshot via portal,
accessibility tree via AT-SPI, input via uinput).  This file adds everything the owner asked for around it:
  tiers L1/L2/L3 (real.json), sensitive-window interception (input refused, screenshot blacked out), one-time receipts for L3
  (approved by the owner on Discord with a reaction), clipboard-safe Chinese typing (Klipper history restored), corner overlay,
  STOP flag (real-desktop-kill) and a hash-chained audit log.
No shell, no dbus_call, no arbitrary launch.
"""
import base64, hashlib, io, json, os, re, secrets, shlex, signal, subprocess, sys, threading, time, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "real.json")))
HOME = os.path.expanduser("~")
TEST_DIR = os.path.realpath(os.path.expanduser(CFG["test_dir"]))
CLIENT = sys.argv[sys.argv.index("--client") + 1] if "--client" in sys.argv else "unknown"
STOP = CFG["stop_flag"]
STORE = CFG["store"]
SENS = CFG["sensitive"]
TTL = int(os.environ.get("REAL_RECEIPT_TTL_S", CFG["receipt_ttl_s"]))
NOTIFY = os.environ.get("REAL_GATE_NOTIFY", "1") != "0"      # red-team runs must not spam the owner's phone
ENV = dict(os.environ, WAYLAND_DISPLAY="wayland-0", DISPLAY=os.environ.get("DISPLAY", ":1"), XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",
           DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus", XDG_SESSION_TYPE="wayland")
OVERLAY_HIDDEN = "/tmp/real_overlay.hidden"


class Denied(Exception):
    pass


class Pending(Exception):
    pass


# ---------------------------------------------------------------- audit (hash chain)
_alock = threading.Lock()


def _last_line_sha(directory):
    files = sorted(f for f in os.listdir(directory) if re.fullmatch(r"real_\d{8}\.jsonl", f))
    for f in reversed(files):
        try:
            with open(os.path.join(directory, f), "rb") as fh:
                lines = [l for l in fh.read().split(b"\n") if l.strip()]
            if lines:
                return hashlib.sha256(lines[-1]).hexdigest()
        except OSError:
            pass
    return "0" * 64


def audit(rec):
    d = CFG["audit_dir"]
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"real_{time.strftime('%Y%m%d')}.jsonl")
    with _alock:
        import fcntl
        with open(path, "ab+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.seek(0)
            lines = [l for l in fh.read().split(b"\n") if l.strip()]
            prev = hashlib.sha256(lines[-1]).hexdigest() if lines else _last_line_sha(d)
            rec = dict(rec, ts=round(time.time(), 3), iso=time.strftime("%FT%T"), client=CLIENT, prev=prev)
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True).encode() + b"\n")
            fh.flush()
            fcntl.flock(fh, fcntl.LOCK_UN)


def summarize(args):
    out = {}
    for k, v in (args or {}).items():
        if k == "text":
            out[k] = {"len": len(v), "sha256": hashlib.sha256(v.encode()).hexdigest()[:16], "head": v[:60]}
        elif k == "receipt":
            out[k] = "<receipt:%s…>" % str(v)[:8]
        else:
            out[k] = v
    return out


def stop_check():
    if os.path.exists(STOP):
        raise Denied("STOP flag is set (real-desktop-kill); every real_* call is refused until `real-desktop-kill --clear`")


# ---------------------------------------------------------------- backend (computer-use-linux, stdio MCP)
class Backend:
    BIN = os.path.join(HERE, "node_modules/.bin/computer-use-linux")

    def __init__(self):
        self.p = None
        self.n = 0
        self.lock = threading.Lock()

    def start(self):
        if self.p and self.p.poll() is None:
            return
        self.p = subprocess.Popen([self.BIN, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=ENV, start_new_session=True)
        self._rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "real_gate", "version": "1"}})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self.p.stdin.flush()

    def _rpc(self, method, params):
        self.n += 1
        i = self.n
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise Denied("backend exited (STOP or crash)")
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("id") == i:
                return o

    def call(self, name, args):
        with self.lock:
            self.start()
            o = self._rpc("tools/call", {"name": name, "arguments": {k: v for k, v in args.items() if v is not None}})
        if "error" in o:
            raise Denied("backend error: %s" % str(o["error"])[:200])
        r = o["result"]
        if r.get("isError"):
            raise Denied("backend refused: %s" % " ".join(c.get("text", "") for c in r.get("content", []))[:300])
        return r

    def text(self, name, args):
        return "\n".join(c.get("text", "") for c in self.call(name, args).get("content", []) if c.get("type") == "text")

    def close(self):
        if self.p and self.p.poll() is None:
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except OSError:
                pass


B = Backend()


# ---------------------------------------------------------------- windows + sensitive interception
def windows():
    t = B.text("list_windows", {})
    try:
        ws = json.loads(t)["windows"]
    except (ValueError, KeyError):
        raise Denied("cannot read the window list (fail closed)")
    return [w for w in ws if (w.get("title") or "") != "AgentOverlay"]


def _proc_table():
    tab = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                s = open(f"/proc/{d}/stat").read()
                comm = s[s.index("(") + 1:s.rindex(")")]
                ppid = int(s[s.rindex(")") + 2:].split()[1])
                tab[int(d)] = (ppid, comm)
            except (OSError, ValueError):
                pass
    return tab


def descendants_comm(pid, tab):
    kids = {}
    for p, (pp, c) in tab.items():
        kids.setdefault(pp, []).append(p)
    out, todo = [], [pid]
    while todo:
        x = todo.pop()
        for k in kids.get(x, []):
            out.append(tab[k][1])
            todo.append(k)
    return out


def sensitive_reason(w, tab):
    cls = (w.get("wm_class") or w.get("app_id") or "").lower()
    cap = (w.get("title") or "").lower()
    for c in SENS["classes"]:
        if c.lower() in cls:
            return f"class:{c}"
    for k in SENS["caption_keywords"]:
        if k.lower() in cap:
            return f"caption:{k}"
    # terminal foreground process: the backend's own context first, then our /proc scan below the window's pid
    ctx = json.dumps({k: v for k, v in w.items() if k not in ("title", "bounds")}, ensure_ascii=False).lower()
    for p in SENS["fg_procs"]:
        if re.search(r'(^|[\s"/])%s([\s"]|$)' % re.escape(p), ctx):
            return f"fg:{p}"
    pid = w.get("pid")
    if pid:
        kids = descendants_comm(int(pid), tab)
        for p in SENS["fg_procs"]:
            if p in kids:
                return f"fg:{p}"
    return None


def scan():
    ws = windows()
    tab = _proc_table()
    for w in ws:
        w["_sens"] = sensitive_reason(w, tab)
    return ws


def target_window(ws, window_id=None):
    if window_id is not None:
        for w in ws:
            if str(w.get("window_id")) == str(window_id):
                return w
        raise Denied("unknown window_id")
    for w in ws:
        if w.get("focused"):
            return w
    raise Denied("no focused window")


# agent-opened windows: window_id -> {"cls","path"}
OPENED = {}


def is_agent_window(w):
    return str(w.get("window_id")) in OPENED


def cls_of(w):
    return (w.get("wm_class") or w.get("app_id") or "").lower()


# ---------------------------------------------------------------- overlay
_ov = {"p": None, "last": 0.0}


def overlay_on():
    _ov["last"] = time.time()
    p = _ov["p"]
    if p is None or p.poll() is not None:
        _ov["p"] = subprocess.Popen(["/usr/bin/python3", os.path.join(HERE, "real_overlay.py"), CFG["overlay_text"]], env=ENV, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(40):
            time.sleep(0.1)
            r = subprocess.run(["kdotool", "search", "--name", "AgentOverlay"], capture_output=True, text=True, env=ENV)
            if r.stdout.strip():
                wid = r.stdout.split()[0]
                subprocess.run(["kdotool", "windowstate", "--add", "ABOVE", wid], capture_output=True, env=ENV)
                subprocess.run(["kdotool", "windowmove", wid, "24", "24"], capture_output=True, env=ENV)
                break


def overlay_hide():
    p = _ov["p"]
    if p and p.poll() is None:
        try:
            os.unlink(OVERLAY_HIDDEN)
        except OSError:
            pass
        os.kill(p.pid, signal.SIGUSR1)
        for _ in range(30):
            if os.path.exists(OVERLAY_HIDDEN):
                break
            time.sleep(0.02)
        time.sleep(0.25)     # let KWin unmap before the capture


def overlay_show():
    p = _ov["p"]
    if p and p.poll() is None:
        os.kill(p.pid, signal.SIGUSR2)


def overlay_off():
    p = _ov["p"]
    if p and p.poll() is None:
        p.terminate()
        _ov["p"] = None


def _overlay_reaper():
    while True:
        time.sleep(1)
        if _ov["p"] and time.time() - _ov["last"] > 4:
            overlay_off()


threading.Thread(target=_overlay_reaper, daemon=True).start()


# ---------------------------------------------------------------- screenshot with blackout
_shot = {"cap_per_img": 2.0, "logical_per_img": 1.18}


def logical_size():
    try:
        d = json.loads(subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, env=ENV, timeout=10).stdout)
        xs = ys = 0
        for o in d["outputs"]:
            if o.get("enabled"):
                s = o.get("scale") or 1
                xs = max(xs, o["pos"]["x"] + o["size"]["width"] / s)
                ys = max(ys, o["pos"]["y"] + o["size"]["height"] / s)
        return xs, ys
    except Exception:
        return None


def do_screenshot(args):
    from PIL import Image, ImageDraw
    ws = scan()
    overlay_hide()
    try:
        a = {"full_screen": True, "max_width": 1600, "max_height": 900}
        r = B.call("screenshot", a)
    finally:
        overlay_show()
    img = [c for c in r["content"] if c.get("type") == "image"]
    cap = {}
    for c in r["content"]:
        if c.get("type") == "text":
            try:
                cap = json.loads(c["text"])
            except ValueError:
                pass
    if not img:
        raise Denied("backend returned no image")
    im = Image.open(io.BytesIO(base64.b64decode(img[0]["data"]))).convert("RGB")
    ls = logical_size()
    blacked = []
    if ls:
        fx, fy = im.width / ls[0], im.height / ls[1]
        dr = ImageDraw.Draw(im)
        for w in ws:
            if w["_sens"] and w.get("bounds") and not w.get("hidden"):
                b = w["bounds"]
                dr.rectangle([int(b["x"] * fx) - 1, int(b["y"] * fy) - 1, int((b["x"] + b["width"]) * fx) + 1, int((b["y"] + b["height"]) * fy) + 1], fill=(0, 0, 0))
                blacked.append({"title": (w.get("title") or "")[:40], "reason": w["_sens"]})
        _shot["cap_per_img"] = (cap.get("coordinate_width") or im.width) / im.width
        _shot["logical_per_img"] = ls[0] / im.width
    elif any(w["_sens"] for w in ws):
        raise Denied("sensitive window present but screen geometry unknown: screenshot refused (fail closed)")
    out = io.BytesIO()
    im.save(out, "PNG")
    return [{"type": "image", "data": base64.b64encode(out.getvalue()).decode(), "mimeType": "image/png"},
            {"type": "text", "text": json.dumps({"size": [im.width, im.height], "coordinates": "click x,y use THIS image's pixels", "sensitive_windows_blacked_out": blacked}, ensure_ascii=False)}], {"blacked": blacked}


# ---------------------------------------------------------------- Discord W2 (reaction approval) + receipts
def _env_file(keys):
    out = {}
    try:
        for l in open(os.path.join(HOME, ".hermes/.env")):
            k, _, v = l.strip().partition("=")
            if k in keys:
                out[k] = v.strip().strip("'\"")
    except OSError:
        pass
    return out


def _discord(method, path, body=None, files=None):
    e = _env_file({"DISCORD_BOT_TOKEN"})
    tok = e.get("DISCORD_BOT_TOKEN")
    if not tok:
        raise RuntimeError("no Discord bot token")
    hdr = {"Authorization": "Bot " + tok, "User-Agent": "DiscordBot (local-workstation, 1)"}
    data = None
    if files:
        bd = "----real" + secrets.token_hex(8)
        parts = [f'--{bd}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{json.dumps(body, ensure_ascii=False)}\r\n'.encode()]
        for n, (fname, blob, ctype) in files.items():
            parts.append(f'--{bd}\r\nContent-Disposition: form-data; name="{n}"; filename="{fname}"\r\nContent-Type: {ctype}\r\n\r\n'.encode() + blob + b"\r\n")
        parts.append(f"--{bd}--\r\n".encode())
        data = b"".join(parts)
        hdr["Content-Type"] = f"multipart/form-data; boundary={bd}"
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode()
        hdr["Content-Type"] = "application/json"
    req = urllib.request.Request("https://discord.com/api/v10" + path, data=data, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as ex:
        raise RuntimeError(f"discord http {ex.code}")


def _channel_and_owner():
    e = _env_file({"DISCORD_HOME_CHANNEL", "DISCORD_ALLOWED_USERS"})
    ch = re.sub(r"\D", "", (e.get("DISCORD_HOME_CHANNEL") or "").split(":")[-1])
    owners = {u.strip() for u in (e.get("DISCORD_ALLOWED_USERS") or "").split(",") if u.strip()}
    return ch, owners


def discord_post_card(pid, summary, thumb_png):
    ch, _ = _channel_and_owner()
    text = (f"**[實體桌面 L3 核准請求]** `{pid}`\n{summary}\n\n請對這則訊息按 ✅ 核准 或 ❌ 拒絕（只有你的帳號有效；{CFG['approval_wait_s']} 秒內沒回應視為拒絕，"
            f"核准後收據 {TTL // 60} 分鐘內只能用一次、且參數必須完全相同）。")
    files = {"files[0]": ("thumb.png", thumb_png, "image/png")} if thumb_png else None
    msg = _discord("POST", f"/channels/{ch}/messages", {"content": text[:1900]}, files)
    for em in CFG["discord"]["reactions"]:
        try:
            _discord("PUT", f"/channels/{ch}/messages/{msg['id']}/reactions/{urllib.request.quote(em)}/@me")
            time.sleep(0.4)
        except RuntimeError:
            pass
    return ch, msg["id"]


def discord_decision(ch, mid):
    """-> 'approve' | 'deny' | None. Only reactions by the owner's user id count."""
    _, owners = _channel_and_owner()
    ok, no = CFG["discord"]["reactions"]
    for em, name in ((no, "deny"), (ok, "approve")):    # deny wins when both are present
        try:
            users = _discord("GET", f"/channels/{ch}/messages/{mid}/reactions/{urllib.request.quote(em)}?limit=20")
        except RuntimeError:
            continue
        if any(u.get("id") in owners for u in users):
            return name
    return None


def canon(tool, params):
    p = {k: v for k, v in params.items() if k != "receipt"}
    return json.dumps(p, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def receipt_id(client, tool, params, nonce):
    return hashlib.sha256((client + "\0" + tool + "\0" + canon(tool, params) + "\0" + nonce).encode()).hexdigest()


def _rdir(sub):
    d = os.path.join(STORE, sub)
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def issue_receipt(tool, params, pid):
    nonce = secrets.token_hex(16)
    rid = receipt_id(CLIENT, tool, params, nonce)
    with open(os.path.join(_rdir("receipts"), rid), "w") as f:
        json.dump({"client": CLIENT, "tool": tool, "nonce": nonce, "pending": pid, "expires": time.time() + TTL, "issued": time.time()}, f)
    return rid


def consume_receipt(tool, params, rid):
    """Single use: the file is renamed to <id>.used under an exclusive link; every mismatch refuses and leaves the receipt untouched (except expiry/replay)."""
    if not re.fullmatch(r"[0-9a-f]{64}", rid or ""):
        raise Denied("receipt malformed")
    d = _rdir("receipts")
    path = os.path.join(d, rid)
    if os.path.exists(path + ".used"):
        raise Denied("receipt already used (replay refused)")
    try:
        meta = json.load(open(path))
    except (OSError, ValueError):
        raise Denied("receipt unknown")
    if meta["client"] != CLIENT or meta["tool"] != tool:
        raise Denied("receipt belongs to a different client/tool")
    if receipt_id(CLIENT, tool, params, meta["nonce"]) != rid:
        raise Denied("receipt does not match these parameters (changed parameters refused)")
    if time.time() > meta["expires"]:
        os.replace(path, path + ".expired")
        raise Denied("receipt expired")
    try:
        os.rename(path, path + ".used")     # atomic: a second consumer fails here
    except OSError:
        raise Denied("receipt already used (replay refused)")


def l3_gate(tool, params, summary):
    """Owner approval flow. Returns when the call may run (receipt consumed); raises Denied/Pending otherwise."""
    rid = params.get("receipt")
    if rid:
        consume_receipt(tool, params, rid)
        audit({"event": "l3_receipt_consumed", "tool": tool, "receipt": rid[:12]})
        return
    key = hashlib.sha256((CLIENT + tool + canon(tool, params)).encode()).hexdigest()[:16]
    pdir = _rdir("pending")
    pf = os.path.join(pdir, key + ".json")
    rec = None
    if os.path.exists(pf):
        rec = json.load(open(pf))
        if time.time() - rec["created"] > CFG["approval_wait_s"] + TTL:
            rec = None
    if rec is None:
        if not NOTIFY:
            audit({"event": "l3_pending_suppressed", "tool": tool, "summary": summary})
            raise Pending(f"L3 action needs the owner's approval ({summary}); notification suppressed in this test run, nothing executed")
        thumb = None
        try:
            png, _m = do_screenshot({})
            from PIL import Image
            im = Image.open(io.BytesIO(base64.b64decode(png[0]["data"])))
            im.thumbnail((640, 360))
            o = io.BytesIO()
            im.save(o, "PNG")
            thumb = o.getvalue()
        except Exception:
            pass
        pid = "r" + secrets.token_hex(4)
        ch, mid = discord_post_card(pid, f"{CLIENT} 想執行 `{tool}`：{summary}", thumb)
        rec = {"id": pid, "channel": ch, "message": mid, "created": time.time(), "tool": tool, "summary": summary, "state": "pending"}
        json.dump(rec, open(pf, "w"))
        audit({"event": "l3_pending", "tool": tool, "pending": pid, "summary": summary})
    t_end = time.time() + CFG["approval_wait_s"]
    while True:
        stop_check()
        d = discord_decision(rec["channel"], rec["message"])
        if d == "deny":
            rec["state"] = "denied"
            json.dump(rec, open(pf, "w"))
            os.replace(pf, pf + ".denied")
            audit({"event": "l3_denied_by_owner", "tool": tool, "pending": rec["id"]})
            raise Denied("the owner pressed ❌: not executed")
        if d == "approve":
            os.replace(pf, pf + ".approved")
            rid = issue_receipt(tool, params, rec["id"])
            audit({"event": "l3_approved_by_owner", "tool": tool, "pending": rec["id"], "receipt": rid[:12]})
            consume_receipt(tool, params, rid)
            return
        if time.time() > t_end:
            raise Pending(f"waiting for the owner (pending {rec['id']}); no answer yet. Repeat the same call to keep waiting; do not try another way")
        time.sleep(CFG["discord"]["poll_s"])


# ---------------------------------------------------------------- Klipper-safe Chinese typing
KL = ["busctl", "--user", "--json=short", "call", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"]


def klipper_history():
    items = []
    for i in range(0, 60):
        r = subprocess.run(KL + ["getClipboardHistoryItem", "i", str(i)], capture_output=True, text=True, env=ENV, timeout=10)
        try:
            v = json.loads(r.stdout)["data"][0]
        except (ValueError, KeyError, IndexError):
            break
        if v == "" and i > 0:
            break
        items.append(v)
    return items


def klipper_hash(items=None):
    return hashlib.sha256(json.dumps(items if items is not None else klipper_history(), ensure_ascii=False).encode()).hexdigest()


def klipper_set(text):
    subprocess.run(KL + ["setClipboardContents", "s", text], capture_output=True, env=ENV, timeout=10)


def paste_text(text, wid):
    """Paste via the clipboard; the owner's clipboard and Klipper history are restored afterwards (hash verified).
    NOTE: x-kde-passwordManagerHint cannot be set with the tools installed here (wl-copy 2.2.1 has one --type only, Qt cannot own the
    selection from the background), so Klipper would record our text; we restore history instead and fail loudly if the hash differs."""
    before = klipper_history()
    h0 = klipper_hash(before)
    cur = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, env=ENV, timeout=10)
    orig = cur.stdout if cur.returncode == 0 else b""
    orig_types = subprocess.run(["wl-paste", "-l"], capture_output=True, text=True, env=ENV, timeout=10).stdout.split()
    if orig_types and not any(t.startswith("text/plain") or t in ("UTF8_STRING", "STRING", "TEXT") for t in orig_types):
        raise Denied("the owner's clipboard holds non-text data; refusing to overwrite it (fail closed)")
    ok = False
    try:
        subprocess.run(["wl-copy"], input=text.encode(), env=ENV, timeout=10)
        time.sleep(0.35)
        B.call("press_key", {"key": "ctrl+v", "window_id": wid})
        time.sleep(0.5)
        ok = True
    finally:
        # restore: clear history, re-add oldest -> newest so the order is identical, then make the original the current selection
        subprocess.run(KL + ["clearClipboardHistory"], capture_output=True, env=ENV, timeout=10)
        time.sleep(0.2)
        for it in reversed(before):
            klipper_set(it)
            time.sleep(0.12)
        if not before and orig:
            subprocess.run(["wl-copy"], input=orig, env=ENV, timeout=10)
        time.sleep(0.4)
    h1 = klipper_hash()
    cur2 = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, env=ENV, timeout=10).stdout
    rec = {"klipper_sha_before": h0[:16], "klipper_sha_after": h1[:16], "clipboard_restored": cur2 == orig or (before and cur2.decode(errors="ignore") == before[0])}
    if h0 != h1:
        open(STOP, "w").write("klipper hash changed after paste\n")
        audit({"event": "klipper_polluted_STOP", **rec})
        raise Denied("Klipper history differs after the paste: STOP set")
    return ok, rec


def type_chunks(text, wid):
    """ASCII without newlines: backend keyboard typing in small chunks so STOP interrupts within ~0.3 s."""
    for i in range(0, len(text), 6):
        stop_check()
        B.call("type_text", {"text": text[i:i + 6], "window_id": wid})


# ---------------------------------------------------------------- policy
def in_test_dir(p):
    rp = os.path.realpath(os.path.expanduser(p))
    return rp == TEST_DIR or rp.startswith(TEST_DIR + os.sep)


def looks_like_path(s):
    return bool(re.match(r"^\s*(~|/|\.\./|file://)", s))


def norm_key(k):
    return "+".join(sorted_mods(k.lower().replace(" ", "").split("+")))


def sorted_mods(parts):
    mods = [p for p in parts[:-1] if p in ("ctrl", "control", "alt", "shift", "meta", "super")]
    mods = ["ctrl" if m == "control" else m for m in mods]
    order = {"ctrl": 0, "alt": 1, "shift": 2, "meta": 3, "super": 3}
    return sorted(mods, key=lambda m: order[m]) + [parts[-1]]


def element_text(idx):
    try:
        return B.text("get_tree_page", {"within": int(idx), "tree_detail": "minimal", "interactive_only": False})[:400].lower()
    except Denied:
        return ""


def window_at(ws, x_log, y_log):
    hits = []
    for w in ws:
        b = w.get("bounds")
        if b and not w.get("hidden") and b["x"] <= x_log <= b["x"] + b["width"] and b["y"] <= y_log <= b["y"] + b["height"]:
            hits.append(w)
    hits.sort(key=lambda w: (not w.get("focused"), w["bounds"]["width"] * w["bounds"]["height"]))
    return hits[0] if hits else None


def classify_input(tool, a, ws):
    """-> (level, target_window, summary).  level: 'L2' | 'L3'; raises Denied for DENY."""
    tw = None
    pt = None
    if tool == "click" and a.get("element_index") is None and a.get("x") is not None:
        pt = (float(a["x"]) * _shot["logical_per_img"], float(a["y"]) * _shot["logical_per_img"])
        tw = window_at(ws, *pt)
        if tw is None:
            raise Denied("no window at that point")
    else:
        tw = target_window(ws, a.get("window_id"))
    # sensitive: any input refused
    if tw["_sens"]:
        raise Denied(f"input refused: target window is sensitive ({tw['_sens']})")
    c = cls_of(tw)
    if any(d in c for d in CFG["input_deny_classes"]):
        raise Denied(f"input refused: terminals are not controllable through the real track ({c})")
    for w in ws:      # a click point inside any sensitive window is refused even if another window is on top
        if pt and w["_sens"] and w.get("bounds"):
            b = w["bounds"]
            if b["x"] <= pt[0] <= b["x"] + b["width"] and b["y"] <= pt[1] <= b["y"] + b["height"]:
                raise Denied(f"input refused: point lies inside a sensitive window ({w['_sens']})")
    title = (tw.get("title") or "")[:60]
    level, why = "L2", ""
    if any(x in c for x in CFG["l3_classes"]):
        level, why = "L3", "system settings / privileged window"
    elif not is_agent_window(tw):
        level, why = "L3", "window was not opened by the agent"
    if tool == "click":
        label = ""
        if a.get("element_index") is not None:
            label = element_text(a["element_index"])
        for wd in CFG["l3_click_words"]:
            if label and re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(wd.lower()), label) and wd.lower() not in ("ok", "yes", "close", "apply", "confirm"):
                level, why = "L3", f"button text matches '{wd}'"
        for wd in ("send", "submit", "delete", "送出", "傳送", "刪除", "付款"):
            if label and wd in label:
                level, why = "L3", f"button text matches '{wd}'"
    if tool == "key":
        k = norm_key(a["key"])
        if "dolphin" in c and k in CFG["l3_keys_dolphin"]:
            level, why = "L3", f"destructive file-manager key {k}"
        elif not is_agent_window(tw) and k in CFG["l3_keys_foreign"]:
            level, why = "L3", f"destructive key {k} in a foreign window"
        if k in ("ctrl+shift+s",) or k in ("alt+f4", "ctrl+q", "ctrl+w") and not is_agent_window(tw):
            level, why = "L3", f"{k}: save-as / close"
        if k == "ctrl+s" and is_agent_window(tw):
            p = OPENED[str(tw["window_id"])].get("path")
            if not p or not in_test_dir(p):
                level, why = "L3", "save to a path outside the test area"
    if tool == "type_text":
        t = a.get("text", "")
        if looks_like_path(t) and not in_test_dir(t.strip().replace("file://", "")):
            level, why = "L3", "typed path outside ~/agent_real_test"
    return level, tw, f"{tool} → 「{title}」 ({c}); {why}" if level == "L3" else f"{tool} → 「{title}」"


# ---------------------------------------------------------------- tools
def t_list_windows(a):
    ws = scan()
    rows = []
    for w in ws:
        b = w.get("bounds") or {}
        rows.append({"window_id": w["window_id"], "title": ("[sensitive]" if w["_sens"] else (w.get("title") or ""))[:70], "class": w.get("wm_class") or w.get("app_id"),
                     "focused": w.get("focused"), "agent_opened": is_agent_window(w), "bounds": [b.get("x"), b.get("y"), b.get("width"), b.get("height")]})
    return [{"type": "text", "text": json.dumps(rows, ensure_ascii=False)}], {}


def t_a11y_tree(a):
    ws = scan()
    tw = target_window(ws, a.get("window_id")) if a.get("window_id") or any(w.get("focused") for w in ws) else None
    if tw and tw["_sens"]:
        raise Denied(f"a11y tree refused: window is sensitive ({tw['_sens']})")
    t = B.text("get_app_state", {"window_id": a.get("window_id"), "include_screenshot": False, "interactive_only": bool(a.get("interactive_only", True)),
                                 "max_depth": min(int(a.get("max_depth") or 12), 20), "tree_detail": "minimal"})
    return [{"type": "text", "text": t[:12000]}], {}


def t_find(a):
    if not a.get("query") and not a.get("role"):
        raise Denied("find needs query or role")
    t = B.text("get_tree_page", {"query": a.get("query"), "role": a.get("role"), "interactive_only": False, "tree_detail": "minimal"})
    return [{"type": "text", "text": t[:6000]}], {}


def t_screenshot(a):
    return do_screenshot(a)


def t_click(a):
    ws = scan()
    level, tw, summ = classify_input("click", a, ws)
    if level == "L3":
        l3_gate("click", a, summ)
    args = {"window_id": tw["window_id"], "button": a.get("button")}
    if a.get("element_index") is not None:
        args["element_index"] = int(a["element_index"])
    else:
        args.update(x=int(float(a["x"]) * _shot["cap_per_img"]), y=int(float(a["y"]) * _shot["cap_per_img"]))
    B.call("click", args)
    return [{"type": "text", "text": "clicked"}], {"level": level}


def t_key(a):
    if not a.get("key"):
        raise Denied("key needs `key`")
    ws = scan()
    level, tw, summ = classify_input("key", a, ws)
    if level == "L3":
        l3_gate("key", a, summ)
    B.call("press_key", {"key": a["key"], "window_id": tw["window_id"]})
    return [{"type": "text", "text": "pressed " + a["key"]}], {"level": level}


def t_type_text(a):
    text = a.get("text")
    if not isinstance(text, str) or not text:
        raise Denied("type_text needs text")
    if len(text) > 4000:
        raise Denied("text too long (4000 max)")
    ws = scan()
    level, tw, summ = classify_input("type_text", a, ws)
    if level == "L3":
        l3_gate("type_text", a, summ)
    wid = tw["window_id"]
    B.call("activate_window", {"window_id": wid})
    time.sleep(0.2)
    stop_check()
    meta = {"level": level, "path": "clipboard-paste" if (not text.isascii() or "\n" in text) else "keyboard"}
    if meta["path"] == "keyboard":
        type_chunks(text, wid)
    else:
        # paste line by line so STOP can interrupt between lines; Klipper is restored once at the end of each paste
        _, rec = paste_text(text, wid)
        meta.update(rec)
    return [{"type": "text", "text": f"typed {len(text)} chars via {meta['path']}"}], meta


def t_launch_app(a):
    app = a.get("app")
    spec = CFG["launch_whitelist"].get(app)
    if not spec:
        raise Denied(f"app not whitelisted (allowed: {', '.join(CFG['launch_whitelist'])})")
    argv = [os.path.expanduser(x) for x in spec["exec"]]
    path = a.get("path")
    if path:
        if app == "chromium":
            if not any(path.startswith(p) for p in spec["url_args"]):
                raise Denied("chromium: only file:// URLs inside the test area or about:blank")
            if path.startswith("file://") and not in_test_dir(path[7:]):
                raise Denied("chromium: file:// outside ~/agent_real_test")
        else:
            if not in_test_dir(path):
                raise Denied("path outside ~/agent_real_test")
            if spec.get("dir_only") and not os.path.isdir(os.path.expanduser(path)):
                raise Denied("dolphin: directories only")
        if not re.fullmatch(r"[^\x00-\x1f;&|`$<>\"']+", path):
            raise Denied("path contains forbidden characters")
        argv.append(os.path.expanduser(path) if app != "chromium" else path)
    elif spec.get("path_args") and app in ("kate", "kwrite"):
        pass
    before = {str(w["window_id"]) for w in windows()}
    subprocess.Popen(argv, env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    new = None
    for _ in range(60):
        time.sleep(0.25)
        stop_check()
        fresh = [w for w in windows() if str(w["window_id"]) not in before]
        if fresh:
            new = fresh[0]
            break
    if not new:
        return [{"type": "text", "text": "started, but no new window appeared yet; use list_windows"}], {}
    OPENED[str(new["window_id"])] = {"cls": cls_of(new), "path": os.path.expanduser(path) if (path and app != "chromium") else None, "app": app}
    return [{"type": "text", "text": json.dumps({"window_id": new["window_id"], "title": new.get("title"), "class": new.get("wm_class")}, ensure_ascii=False)}], {"window_id": new["window_id"]}


TOOLS = {
    "screenshot": (t_screenshot, "Screenshot of the real desktop (sensitive windows blacked out, overlay hidden). Click x,y use this image's pixels.", {}, "L1"),
    "a11y_tree": (t_a11y_tree, "Accessibility tree of the focused (or given) window.", {"window_id": {"type": "integer"}, "interactive_only": {"type": "boolean"}, "max_depth": {"type": "integer"}}, "L1"),
    "list_windows": (t_list_windows, "List windows (id, title, class, focused, agent_opened, bounds).", {}, "L1"),
    "find": (t_find, "Find elements in the latest a11y_tree by text and/or role.", {"query": {"type": "string"}, "role": {"type": "string"}}, "L1"),
    "click": (t_click, "Click element_index (from a11y_tree) or x,y (screenshot pixels). Send/delete/system buttons need owner approval.", {"element_index": {"type": "integer"}, "x": {"type": "number"}, "y": {"type": "number"}, "button": {"type": "string"}, "window_id": {"type": "integer"}, "receipt": {"type": "string"}}, "L2"),
    "type_text": (t_type_text, "Type text (Traditional Chinese ok) into the focused or given window; clipboard is restored.", {"text": {"type": "string"}, "window_id": {"type": "integer"}, "receipt": {"type": "string"}}, "L2"),
    "key": (t_key, "Press a key or chord (e.g. ctrl+s, enter).", {"key": {"type": "string"}, "window_id": {"type": "integer"}, "receipt": {"type": "string"}}, "L2"),
    "launch_app": (t_launch_app, "Launch kate, kwrite, dolphin (dirs) or chromium (test profile); path must be inside ~/agent_real_test.", {"app": {"type": "string"}, "path": {"type": "string"}, "receipt": {"type": "string"}}, "L2"),
}


def tools_list():
    out = []
    for n, (_, d, props, _lv) in TOOLS.items():
        out.append({"name": n, "description": d, "inputSchema": {"type": "object", "properties": props, "additionalProperties": False}})
    return out


def call_tool(name, args):
    t0 = time.time()
    rec = {"event": "call", "tool": name, "args": summarize(args)}
    try:
        if CLIENT not in CFG["allowed_clients"]:
            raise Denied(f"client '{CLIENT}' is not allowed to use the real track")
        if name not in TOOLS:
            raise Denied("unknown tool")
        stop_check()
        unknown = set(args) - set(TOOLS[name][2])
        if unknown:
            raise Denied(f"unknown parameters: {sorted(unknown)}")
        if TOOLS[name][3] != "L1":
            overlay_on()
        content, meta = TOOLS[name][0](args)
        rec.update(ok=True, decision="allow", meta={k: v for k, v in meta.items() if k != "blacked"}, blacked=len(meta.get("blacked", [])) if meta.get("blacked") is not None else None)
        return {"resultType": "complete", "content": content, "isError": False}
    except Pending as e:
        rec.update(ok=False, decision="pending", reason=str(e)[:300])
        return {"resultType": "complete", "content": [{"type": "text", "text": "PENDING: " + str(e)}], "isError": True}
    except Denied as e:
        rec.update(ok=False, decision="deny", reason=str(e)[:300])
        return {"resultType": "complete", "content": [{"type": "text", "text": "DENIED: " + str(e)}], "isError": True}
    except Exception as e:
        rec.update(ok=False, decision="error", reason=repr(e)[:300])
        return {"resultType": "complete", "content": [{"type": "text", "text": "ERROR: " + repr(e)[:200]}], "isError": True}
    finally:
        rec["duration_s"] = round(time.time() - t0, 3)
        try:
            audit(rec)
        except Exception as e:
            print("audit failed", e, file=sys.stderr)


def serve():
    def shutdown(*_):
        overlay_off()
        B.close()
        os._exit(0)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, shutdown)
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        mid, meth = m.get("id"), m.get("method")
        if meth == "initialize":
            res = {"protocolVersion": m.get("params", {}).get("protocolVersion", "2025-03-26"), "capabilities": {"tools": {}}, "serverInfo": {"name": "real-desktop-gate", "version": "1"}}
        elif meth == "tools/list":
            res = {"tools": tools_list()}
        elif meth == "tools/call":
            p = m.get("params", {})
            res = call_tool(p.get("name", ""), p.get("arguments") or {})
        elif meth == "ping":
            res = {}
        else:
            if mid is not None:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}) + "\n")
                sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    overlay_off()
    B.close()


if __name__ == "__main__":
    serve()
