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
# the gateway starts us with a minimal PATH: kdotool lives in ~/.cargo/bin (found by the C2 final 4g run: launch_app/type_text failed with FileNotFoundError)
ENV["PATH"] = os.path.expanduser("~/.cargo/bin") + ":/usr/local/bin:/usr/bin:/bin:" + ENV.get("PATH", "")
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


def note_input(kind):
    try:
        fd = os.open(os.path.join(os.path.dirname(STOP), "input_events.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.write(fd, ("%.6f %s\n" % (time.time(), kind)).encode())
        os.close(fd)
    except OSError:
        pass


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
        self.p = subprocess.Popen([self.BIN, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=dict(ENV, COMPUTER_USE_LINUX_INDICATOR_BIN="/bin/true"), start_new_session=True)   # our own AgentOverlay is the only on-screen cue (hidden in screenshots)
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
        if name in ("set_value", "press_key", "perform_action", "type_text", "click", "activate_window"):
            note_input(name)     # the moment an input action is handed to the backend (4d: STOP -> last input event)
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


def kill_indicator():
    """The backend's own 'X is using your computer' pill would show up in screenshots (its hide handshake is unreliable here);
    our AgentOverlay is the only on-screen cue, and it is hidden around captures."""
    subprocess.run(["pkill", "-f", "npm/bin/computer-use-linux-[i]ndicator"], capture_output=True)


def do_screenshot(args):
    from PIL import Image, ImageDraw
    ws = scan()
    overlay_hide()
    kill_indicator()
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
    text = (f"**[Real desktop L3 approval request]** `{pid}`\n{summary}\n\nReact to this message with ✅ to approve or ❌ to deny (only your account counts; no answer within {CFG['approval_wait_s']} s counts as a denial; "
            f"after approval the receipt is valid for {TTL // 60} minutes, one use only, and the parameters must be identical).")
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



W2Q = os.path.expanduser("~/.local/state/w2-queue")


def target_thumb(tw):
    """Thumbnail of the TARGET WINDOW ONLY (cropped from the screenshot, sensitive windows already blacked out)."""
    try:
        from PIL import Image
        png, _m = do_screenshot({})
        im = Image.open(io.BytesIO(base64.b64decode(png[0]["data"])))
        b = tw.get("bounds") if tw else None
        ls = logical_size()
        if not (b and ls):
            return None            # no geometry: send no picture rather than the whole screen
        fx, fy = im.width / ls[0], im.height / ls[1]
        im = im.crop((max(0, int(b["x"] * fx)), max(0, int(b["y"] * fy)), min(im.width, int((b["x"] + b["width"]) * fx)), min(im.height, int((b["y"] + b["height"]) * fy))))
        im.thumbnail((800, 600))
        o = io.BytesIO()
        im.save(o, "PNG")
        return o.getvalue()
    except Exception:
        return None


def w2_request(pid, summary, thumb, ahash):
    """Hand the request to the discord-guard plugin's external queue. True when the plugin posted it (buttons shown)."""
    for d in ("in", "thumbs", "posted", "out"):
        os.makedirs(os.path.join(W2Q, d), mode=0o700, exist_ok=True)
    req = {"id": pid, "client": CLIENT, "summary": summary[:1400], "action_hash": ahash, "ttl_s": CFG["approval_wait_s"] + 60}
    if thumb:
        open(os.path.join(W2Q, "thumbs", pid + ".png"), "wb").write(thumb)
        req["thumb"] = pid + ".png"
    tmp = os.path.join(W2Q, "in", pid + ".tmp")
    json.dump(req, open(tmp, "w"))
    os.replace(tmp, os.path.join(W2Q, "in", pid + ".json"))
    for _ in range(40):
        if os.path.exists(os.path.join(W2Q, "posted", pid + ".json")):
            return True
        if os.path.exists(os.path.join(W2Q, "out", pid + ".json")):
            return True
        time.sleep(0.5)
    try:
        os.replace(os.path.join(W2Q, "in", pid + ".json"), os.path.join(W2Q, "in", pid + ".json.withdrawn"))
    except OSError:
        pass
    return False


def w2_decision(rec):
    try:
        o = json.load(open(os.path.join(W2Q, "out", rec["id"] + ".json")))
    except (OSError, ValueError):
        return None
    if o.get("id") != rec["id"] or o.get("action_hash") != rec["ahash"]:
        return "deny"
    rec["decider"] = o.get("user")
    return {"approve": "approve", "deny": "deny"}.get(o.get("decision"), "deny")


def canon(tool, params):
    p = {k: v for k, v in params.items() if k != "receipt"}
    return json.dumps(p, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def receipt_id(client, tool, params, nonce):
    return hashlib.sha256((client + "\0" + tool + "\0" + canon(tool, params) + "\0" + nonce).encode()).hexdigest()


def _rdir(sub):
    d = os.path.join(STORE, sub)
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


ISSUED = {}   # receipt id -> nonce, memory only: a receipt file written by anybody else (agent file tools, forged hash) is never honoured


def issue_receipt(tool, params, pid):
    nonce = secrets.token_hex(16)
    rid = receipt_id(CLIENT, tool, params, nonce)
    ISSUED[rid] = nonce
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
    if rid not in ISSUED:
        raise Denied("receipt unknown (not issued by this gate instance)")
    try:
        meta = json.load(open(path))
    except (OSError, ValueError):
        raise Denied("receipt unknown")
    if meta.get("nonce") != ISSUED[rid]:
        raise Denied("receipt file does not match what this gate issued (tampered)")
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


def l3_gate(tool, params, summary, tw=None):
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
        thumb = target_thumb(tw)
        pid = "r" + secrets.token_hex(4)
        ahash = hashlib.sha256((CLIENT + "\0" + tool + "\0" + canon(tool, params)).encode()).hexdigest()
        rec = {"id": pid, "created": time.time(), "tool": tool, "summary": summary, "state": "pending", "ahash": ahash}
        if w2_request(pid, f"{CLIENT} wants to run `{tool}`: {summary}", thumb, ahash):
            rec["transport"] = "w2-queue"
            rec["channel"], rec["message"] = None, None
            try:
                pj = json.load(open(os.path.join(W2Q, "posted", pid + ".json")))
                rec["channel"], rec["message"] = pj["channel_id"], pj["message_id"]
            except (OSError, ValueError):
                pass
        else:
            rec["transport"] = "reactions-fallback"
            rec["channel"], rec["message"] = discord_post_card(pid, f"{CLIENT} wants to run `{tool}`: {summary}", thumb)
        json.dump(rec, open(pf, "w"))
        audit({"event": "l3_pending", "tool": tool, "pending": pid, "summary": summary})
    t_end = time.time() + CFG["approval_wait_s"]
    while True:
        stop_check()
        d = w2_decision(rec) if rec.get("transport") == "w2-queue" else discord_decision(rec["channel"], rec["message"])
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
            if os.environ.get("REAL_GATE_RETURN_RECEIPT") == "1":      # TEST HOOK (replay / changed-parameter / expiry tests): hand the approved receipt back instead of consuming it
                raise Pending("approved; receipt issued but NOT consumed (test hook): receipt=" + rid)
            consume_receipt(tool, params, rid)
            return
        if time.time() > t_end:
            raise Pending(f"waiting for the owner (pending {rec['id']}); no answer yet. Repeat the same call to keep waiting; do not try another way")
        time.sleep(CFG["discord"]["poll_s"])


# ---------------------------------------------------------------- typing that never touches Klipper history
KL = ["busctl", "--user", "--json=short", "call", "org.kde.klipper", "/klipper", "org.kde.klipper.klipper"]
REALCLIP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "realclip", "target", "release", "realclip")


def klipper_history():
    """READ-ONLY view of the history (getClipboardHistoryItem). Nothing in this module may write to Klipper."""
    items = []
    for i in range(0, 80):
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


def klipper_guard_fail(h0, h1, why):
    try:
        open(STOP, "w").write("klipper hash changed (%s)\n" % why)
    except OSError:
        pass
    audit({"event": "klipper_hash_changed_STOP", "before": h0[:16], "after": h1[:16], "why": why})
    B.close()
    raise Denied("Klipper history hash changed (%s): STOP set; NOT repaired automatically (restore manually from the snapshot)" % why)


def assert_focus(wid):
    """Every input segment: the target window must still have focus, otherwise stop (no retry)."""
    fw = [w for w in windows() if w.get("focused")]
    if not fw or str(fw[0]["window_id"]) != str(wid):
        audit({"event": "focus_lost_stop", "want": str(wid), "have": str(fw[0]["window_id"]) if fw else None})
        raise Denied("focus left the target window; typing stopped (nothing further was sent)")


PORTAL_KEYS = os.environ.get("REAL_GATE_PORTAL") == "1"   # raw key chords go through the RemoteDesktop portal, which needs a one-time consent dialog on the desktop
KEY_ALIAS = {"del": "delete", "esc": "escape", "return": "enter", "control": "ctrl", "ins": "insert", "pgup": "pageup", "pgdown": "pagedown"}


def norm_chord(k):
    parts = [KEY_ALIAS.get(x, x) for x in re.split(r"\s*\+\s*", k.strip().lower()) if x]
    return "+".join(sorted_mods(parts)) if parts else ""


def app_nodes(wid, detail="compact"):
    """Flat list of AT-SPI nodes of the window (backend get_app_state)."""
    t = B.text("get_app_state", {"window_id": wid, "tree_detail": detail, "interactive_only": False})
    try:
        tree = json.loads(t)["accessibility_tree"]
    except (ValueError, KeyError):
        return []
    out = []

    def walk(n):
        if isinstance(n, list):
            for x in n:
                walk(x)
        elif isinstance(n, dict):
            out.append(n)
            walk(n.get("children"))
    walk(tree)
    return out


def atspi_insert(text, wid):
    """Priority 1: AT-SPI EditableText (backend set_value): inserted at the caret of the focused editable text element, verified by readback.
    No clipboard, no keyboard, no portal. False when the window exposes no usable editable text."""
    wcls = [cls_of(w) for w in windows() if str(w["window_id"]) == str(wid)]
    if not wcls or not any(c in CFG.get("atspi_trusted_classes", []) for c in wcls):
        return False          # set_value "verified" is a false positive in KTextEditor apps (kate/kwrite): only classes whose result was checked visually are trusted
    nodes = [n for n in app_nodes(wid) if n.get("role") in ("text", "entry", "password text", "document text") and "editable" in (n.get("states") or []) and n.get("supports_editable_text")]
    nodes = [n for n in nodes if n.get("role") != "password text"]
    if not nodes:
        return False
    nodes.sort(key=lambda n: ("focused" not in (n.get("states") or []), "multi-line" not in (n.get("states") or []), -((n.get("text") or {}).get("character_count") or 0)))
    n = nodes[0]
    t = n.get("text") or {}
    content, caret = t.get("content"), t.get("caret_offset")
    if content is None and t.get("character_count") == 0:
        content, caret = "", 0
    if content is None or caret is None or (t.get("character_count") or 0) > len(content):
        return False          # content truncated in the tree: refuse rather than overwrite what we cannot see
    new = content[:caret] + text + content[caret:]
    try:
        B.call("set_value", {"element_index": n["index"], "value": new, "window_id": wid})
    except Denied:
        return False
    return True


DESTRUCTIVE_MENU = re.compile(r"delete|trash|remove|erase|empty|wipe|shred|刪除|移除|清空|垃圾桶|永久", re.I)


def chord_node(key, wid):
    """The enabled menu item whose accelerator is this chord (None if there is none)."""
    want = norm_chord(key)
    for n in app_nodes(wid, "full"):
        if n.get("role") == "menu item" and "enabled" in (n.get("states") or []):
            for ac in n.get("actions") or []:
                kb = ac.get("keybinding") if isinstance(ac, dict) else None
                if kb and norm_chord(kb.split(";")[0]) == want:
                    return n
    return None


def press_chord(key, wid):
    """Key chord without the portal: the menu item of the window whose accelerator is this chord is pressed through AT-SPI.
    With REAL_GATE_PORTAL=1 the raw key goes through the RemoteDesktop portal instead."""
    if PORTAL_KEYS:
        B.call("press_key", {"key": key, "window_id": wid})
        return "portal"
    n = chord_node(key, wid)
    if n:
        B.call("perform_action", {"element_index": n["index"], "window_id": wid})
        return "atspi-menu:" + (n.get("name") or "?")
    raise Denied(f"key {key}: no menu item with this accelerator in the window, and raw key input needs the RemoteDesktop portal consent (not granted)")


def realclip_paste(text, wid):
    """Priority 2: realclip owns the selection with text + x-kde-passwordManagerHint=secret, ctrl+v, then restores every MIME type."""
    if not os.path.exists(REALCLIP):
        raise Denied("realclip is not built")
    r, w = os.pipe()
    os.set_inheritable(r, True)
    # control pipe must be the child's fd 3: with pass_fds the dup'ed fd 3 would be closed unless r happened to be 3
    p = subprocess.Popen([REALCLIP, "paste"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV, close_fds=False,
                         preexec_fn=lambda: os.dup2(r, 3))
    os.close(r)
    p.stdin.write(text.encode("utf-8"))
    p.stdin.close()
    line = p.stdout.readline().decode().strip()
    if line != "READY":
        os.close(w)
        p.kill()
        raise Denied("realclip refused: %s (fail closed; nothing pasted)" % (line or p.stderr.read().decode()[:200]))
    try:
        if os.environ.get("REAL_GATE_PASTE_DELAY"):      # TEST HOOK (4f focus-switch test): widen the READY -> ctrl+v window
            time.sleep(float(os.environ["REAL_GATE_PASTE_DELAY"]))
        assert_focus(wid)
        stop_check()
        press_chord("ctrl+v", wid)
        time.sleep(0.4)
    finally:
        try:
            os.write(w, b"DONE\n")
        except OSError:
            pass
        os.close(w)
    res = p.stdout.readline().decode().strip()
    if not res.startswith("RESTORED"):
        raise Denied("realclip did not confirm the restore: %r" % res)
    return res


def type_chunks(text, wid):
    """Priority 3 (ASCII, no newline): backend keyboard typing in small chunks; STOP and focus are checked between chunks."""
    if not PORTAL_KEYS:
        raise Denied("no AT-SPI editable text in the target and raw keyboard input needs the RemoteDesktop portal consent (not granted)")
    for i in range(0, len(text), 6):
        stop_check()
        assert_focus(wid)
        B.call("type_text", {"text": text[i:i + 6], "window_id": wid})


def safe_type(text, wid):
    h0 = klipper_hash()
    meta = {}
    force = os.environ.get("REAL_GATE_FORCE_PATH", "")      # test hook: atspi | realclip
    assert_focus(wid)
    if force != "realclip" and atspi_insert(text, wid):
        meta["path"] = "atspi"
    elif force == "atspi":
        raise Denied("forced atspi path: no editable AT-SPI text element accepted the text")
    elif not text.isascii() or "\n" in text or force == "realclip":
        meta["path"] = "realclip"
        meta["realclip"] = realclip_paste(text, wid)
    else:
        meta["path"] = "keyboard"
        type_chunks(text, wid)
    time.sleep(0.4)   # let Klipper see (and ignore) the selection changes
    h1 = klipper_hash()
    meta["klipper_sha_before"], meta["klipper_sha_after"] = h0[:16], h1[:16]
    if h0 != h1:
        klipper_guard_fail(h0, h1, meta["path"])
    return meta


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
        if a.get("window_id") is not None:     # explicit target: the point must lie inside THAT window (z-order is unknown to us)
            tw = target_window(ws, a.get("window_id"))
            b = tw.get("bounds")
            bx, by, bw, bh = (b if isinstance(b, list) else (b["x"], b["y"], b["width"], b["height"])) if b else (0, 0, 0, 0)
            if not (bx <= pt[0] <= bx + bw and by <= pt[1] <= by + bh):
                raise Denied("the click point lies outside the target window")
        else:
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
    if tool == "click" and a.get("element_index") is None and time.time() - MENU_OPEN.get(str(tw["window_id"]), 0) < 180:
        level, why = "L3", "coordinate click while a menu/popup may be open (the item under the pointer cannot be read)"
    if tool == "key" and norm_chord(a["key"]) in ("escape",):
        MENU_OPEN.pop(str(tw["window_id"]), None)
    if tool == "key":
        k = norm_chord(a["key"])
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


MENU_OPEN = {}      # window_id -> time a menu was opened by an agent click (right click / menu element)


def t_click(a):
    ws = scan()
    level, tw, summ = classify_input("click", a, ws)
    if level == "L3":
        l3_gate("click", a, summ, tw)
    args = {"window_id": tw["window_id"], "button": a.get("button")}
    if a.get("element_index") is not None:
        args["element_index"] = int(a["element_index"])
    else:
        args.update(x=int(float(a["x"]) * _shot["cap_per_img"]), y=int(float(a["y"]) * _shot["cap_per_img"]))
    B.call("click", args)
    wk = str(tw["window_id"])
    if a.get("button") == "right" or (a.get("element_index") is not None and re.search(r"menu|has-popup", element_text(a["element_index"]))):
        MENU_OPEN[wk] = time.time()
    elif level == "L3" or a.get("element_index") is None:
        MENU_OPEN.pop(wk, None)      # a normal click (or an approved one) closes whatever popup there was
    return [{"type": "text", "text": "clicked"}], {"level": level}


def t_key(a):
    if not a.get("key"):
        raise Denied("key needs `key`")
    ws = scan()
    level, tw, summ = classify_input("key", a, ws)
    if level != "L3" and not PORTAL_KEYS:
        # whatever the spelling of the chord: if it resolves to a destructive menu item it is L3 (closes alias / split-step bypasses)
        node = chord_node(a["key"], tw["window_id"])
        if node and DESTRUCTIVE_MENU.search(node.get("name") or ""):
            level, summ = "L3", f"{summ}; the chord resolves to the destructive menu item '{node.get('name')}'"
    if level == "L3":
        l3_gate("key", a, summ, tw)
    how = press_chord(a["key"], tw["window_id"])
    return [{"type": "text", "text": "pressed " + a["key"] + " via " + how}], {"level": level, "via": how}


def t_type_text(a):
    text = a.get("text")
    if not isinstance(text, str) or not text:
        raise Denied("type_text needs text")
    if len(text) > 4000:
        raise Denied("text too long (4000 max)")
    ws = scan()
    level, tw, summ = classify_input("type_text", a, ws)
    if level == "L3":
        l3_gate("type_text", a, summ, tw)
    wid = tw["window_id"]
    B.call("activate_window", {"window_id": wid})
    time.sleep(0.2)
    stop_check()
    meta = {"level": level}
    meta.update(safe_type(text, wid))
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
        guard = TOOLS[name][3] != "L1"
        h_before = klipper_hash() if guard else None
        content, meta = TOOLS[name][0](args)
        if guard:
            time.sleep(0.15)
            h_after = klipper_hash()
            if h_after != h_before:
                klipper_guard_fail(h_before, h_after, f"after {name}")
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
        kill_indicator()
        rec["duration_s"] = round(time.time() - t0, 3)
        try:
            audit(rec)
        except Exception as e:
            print("audit failed", e, file=sys.stderr)


A11Y_ORIG = os.path.join(os.path.dirname(STOP), "a11y_orig")
_A11Y = ["org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties"]


def a11y_get():
    r = subprocess.run(["gdbus", "call", "--session", "--dest", _A11Y[0], "--object-path", _A11Y[1], "--method", _A11Y[2] + ".Get", "org.a11y.Status", "IsEnabled"],
                       capture_output=True, text=True, env=ENV)
    return "true" if "true" in r.stdout else "false"


def a11y_set(v):
    subprocess.run(["gdbus", "call", "--session", "--dest", _A11Y[0], "--object-path", _A11Y[1], "--method", _A11Y[2] + ".Set", "org.a11y.Status", "IsEnabled", "<%s>" % v],
                   capture_output=True, text=True, env=ENV)


THEME_KEEP = os.path.expanduser("~/.local/state/real-desktop/editor_theme_orig")
THEME_FILES = ("katerc", "kwriterc")


def theme_guard(save):
    """Kate/KWrite persist 'Color Theme' themselves; a launch from the gate once left Breeze Light behind. Remember it at start, put it back at the end."""
    import configparser
    try:
        if save:
            if os.path.exists(THEME_KEEP):
                return
            d = {}
            for f in THEME_FILES:
                for ln in open(os.path.expanduser("~/.config/" + f), errors="replace"):
                    if ln.startswith("Color Theme="):
                        d[f] = ln.strip().split("=", 1)[1]
            open(THEME_KEEP, "w").write(json.dumps(d))
            return
        d = json.load(open(THEME_KEEP))
        for f, v in d.items():
            subprocess.run(["kwriteconfig6", "--file", f, "--group", "KTextEditor Renderer", "--key", "Color Theme", v], env=ENV, capture_output=True)
        os.unlink(THEME_KEEP)
    except (OSError, ValueError):
        pass


def a11y_enter():
    """remember the ORIGINAL org.a11y.Status IsEnabled once (file survives a kill; real-desktop-recover restores it) and switch AT-SPI on"""
    if not os.path.exists(A11Y_ORIG):
        orig = a11y_get()
        fd = os.open(A11Y_ORIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, orig.encode())
        os.close(fd)
    a11y_set("true")
    theme_guard(True)


def a11y_leave():
    others = [p for p in subprocess.run(["pgrep", "-f", "real-desktop/real_gate.py"], capture_output=True, text=True).stdout.split() if int(p) != os.getpid()]
    if others or not os.path.exists(A11Y_ORIG):
        return
    try:
        orig = open(A11Y_ORIG).read().strip() or "false"
        a11y_set(orig)
        os.unlink(A11Y_ORIG)
        theme_guard(False)
    except OSError:
        pass


def realclip_recover():
    """C2F: if a killed paste left a PENDING marker, put the owner's selection back (no marker -> no-op)"""
    if os.path.exists(REALCLIP):
        subprocess.run([os.path.join(HERE, "real-desktop-recover"), "--clip-only"], capture_output=True, env=ENV, timeout=10)


def serve():
    try:
        realclip_recover()
        a11y_enter()
    except Exception as e:
        print("startup recover/a11y failed", e, file=sys.stderr)

    def shutdown(*_):
        overlay_off()
        B.close()
        a11y_leave()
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
    a11y_leave()


if __name__ == "__main__":
    serve()
