#!/usr/bin/python3
"""C2 real-desktop Action Gateway (stdio MCP server, one per client, started lazily by mcp-gateway for group /mcp/real).

Backend (third party, pinned in package-lock): @avifen/computer-use-linux  (windows via KWin scripting, screenshot via portal,
accessibility tree via AT-SPI, input via uinput).  This file adds everything the owner asked for around it:
  tiers L1/L2/L3 (real.json), sensitive-window interception (input refused, screenshot blacked out), one-time receipts for L3
  (approved by the owner on Discord with a reaction), clipboard-safe Chinese typing (Klipper history restored), corner overlay,
  STOP flag (real-desktop-kill) and a hash-chained audit log.
C3: arbitrary apps and terminals are allowed; hard blocks (card numbers, CVV, password managers, Klipper, password prompts) and L3 (payment submits, credential fields) come from /etc/agent-guard/policy.json.
"""
import base64, hashlib, io, json, os, re, secrets, shlex, signal, subprocess, sys, threading, time, urllib.request, urllib.error

HERE = "/mnt/c/ai_tools/real-desktop"          # backend (node_modules), realclip and overlay stay here; the gate itself runs from /usr/local/lib/agent-guard (root-owned)
POLICY_PATH = "/etc/agent-guard/policy.json"
try:
    POL = json.load(open(POLICY_PATH))
    R = POL["real"]
    assert POL["version"] >= 3
except Exception as _e:                       # fail closed: no policy, no real desktop
    print(f"agent-guard policy unreadable ({POLICY_PATH}: {_e!r}); the real gate refuses to start", file=sys.stderr)
    sys.exit(78)
HOME = os.path.expanduser("~")
CFG = {"allowed_clients": R["allowed_clients"], "test_dir": POL["paths"]["test_dir"], "receipt_ttl_s": R["receipt_ttl_s"], "approval_wait_s": R["approval_wait_s"],
       "audit_dir": POL["paths"]["audit_dir"], "store": POL["paths"]["gate_store"], "overlay_text": R["overlay_text"], "discord": {"reactions": ["\u2705", "\u274c"], "poll_s": 3}}
TEST_DIR = os.path.realpath(os.path.expanduser(CFG["test_dir"]))
CLIENT = sys.argv[sys.argv.index("--client") + 1] if "--client" in sys.argv else "unknown"
ROOT_STOP = POL["paths"]["stop_flag"]         # written by root only (agent-guard-stop); the legacy user flag is honoured too
STORE = CFG["store"]
STOP = os.path.join(STORE, "STOP")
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
        with open(path, "ab") as fh:     # C3: write side is a pure O_APPEND fd (the audit file is chattr +a); the chain tail is read through a separate read-only fd
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                with open(path, "rb") as rf:
                    lines = [l for l in rf.read().split(b"\n") if l.strip()]
            except OSError:
                lines = []
            prev = hashlib.sha256(lines[-1]).hexdigest() if lines else _last_line_sha(d)
            rec = dict(rec, ts=round(time.time(), 3), iso=time.strftime("%FT%T"), client=CLIENT, prev=prev)
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True).encode() + b"\n")
            fh.flush()
            fcntl.flock(fh, fcntl.LOCK_UN)
    try:
        subprocess.Popen(["logger", "-t", "agent-guard", "-p", "authpriv.info", "--", "real_gate " + json.dumps({k: v for k, v in rec.items() if k != "prev"}, ensure_ascii=False)[:1500]],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def summarize(args):
    out = {}
    for k, v in (args or {}).items():
        if k == "text":
            out[k] = {"len": len(v), "sha256": hashlib.sha256(v.encode()).hexdigest()[:16], "head": re.sub(r"\d{5,}", "***", v[:60])}
        elif k == "receipt":
            out[k] = "<receipt:%s…>" % str(v)[:8]
        else:
            out[k] = v
    return out


def note_input(kind):
    try:
        fd = os.open(os.path.join(STORE, "input_events.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.write(fd, ("%.6f %s\n" % (time.time(), kind)).encode())
        os.close(fd)
    except OSError:
        pass


def stop_check():
    if os.path.exists(ROOT_STOP) or os.path.exists(STOP):
        raise Denied("STOP flag is set (agent-kill); every real_* call is refused until the owner runs `agent-kill --clear`")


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


TERM_CLASSES = [c.lower() for c in R["terminals"]["classes"]]


PROMPT_PROGS = {"sudo", "sudo-rs", "su", "doas", "pkexec", "ssh", "passwd", "gpg", "gpg2", "gpg-agent", "pinentry", "kinit", "openssl", "mysql", "psql", "sshpass", "ssh-add", "cryptsetup", "mount.cifs", "git-credential", "unlock", "bw", "op"}


def tty_password_prompt(pid, tab):
    """a terminal tab waits for a password when its pty is in canonical mode with echo OFF (sudo, su, passwd, ssh, gpg ... all do this)"""
    kids, todo, ptys, comms = {}, [pid], set(), set()
    for p, (pp, c) in tab.items():
        kids.setdefault(pp, []).append(p)
    seen = 0
    while todo and seen < 400:
        x = todo.pop(); seen += 1
        comms.add(tab.get(x, (0, ""))[1])
        try:
            fd0 = os.readlink(f"/proc/{x}/fd/0")
            if fd0.startswith("/dev/pts/"):
                ptys.add(fd0)
        except OSError:
            pass
        todo.extend(kids.get(x, []))
    for t in ptys:
        try:
            o = subprocess.run(["stty", "-F", t, "-a"], capture_output=True, text=True, timeout=1).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if re.search(r"(?<!\S)-echo(?!\S)", o) and (not re.search(r"(?<!\S)-icanon(?!\S)", o) or (comms & PROMPT_PROGS)):
            return t   # sudo/su/ssh ... read the password in raw mode (-icanon -echo); a plain shell line editor is -icanon -echo too, so those need a prompting program below the terminal
    return None


def sensitive_reason(w, tab):
    cls = (w.get("wm_class") or w.get("app_id") or "").lower()
    cap = (w.get("title") or "").lower()
    hb = R["hard_block"]
    for c in hb["password_manager_classes"]:
        if c.lower() in cls:
            return f"password-manager:{c}"
    for k in hb["password_manager_caption_words"]:
        if k.lower() in cap:
            return f"password-manager-caption:{k}"
    for c in R["l3_classes"]:
        if c.lower() in cls:
            return f"auth-dialog:{c}"
    if any(t in cls for t in TERM_CLASSES) and w.get("pid"):
        t = tty_password_prompt(int(w["pid"]), tab)
        if t:
            return f"password-prompt:{t}"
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
    d = {"approve": "approve", "deny": "deny"}.get(o.get("decision"), "deny")
    if d == "approve":   # the decision file is writable by the agent's own uid: an approval only counts when the real Discord card says so too
        try:
            pj = json.load(open(os.path.join(W2Q, "posted", rec["id"] + ".json")))
            ok = False
            for _try in range(8):    # the plugin edits the card a moment after it writes the decision
                m = _discord("GET", f"/channels/{pj['channel_id']}/messages/{pj['message_id']}")
                body = m.get("content", "")
                ok = (rec["id"] in body and rec["ahash"][:16] in body and body.rstrip().endswith("Approved (once)")
                      and (m.get("author") or {}).get("bot") is True)
                if ok:
                    break
                time.sleep(1)
        except Exception as e:
            audit({"event": "w2_card_verify_error", "pending": rec["id"], "error": str(e)[:120]})
            ok = False
        if not ok:
            audit({"event": "w2_approval_not_confirmed_by_card", "pending": rec["id"]})
            return "deny"
    return d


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
REALCLIP = os.path.join(HERE, "realclip", "target", "release", "realclip")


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
    try:   # the brake must not be removable by an agent: also set the ROOT flag (only the owner's password clears it)
        subprocess.run(["sudo", "-n", "/usr/local/sbin/agent-guard-stop", "klipper-guard"], capture_output=True, timeout=10)
    except Exception:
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


PORTAL_KEYS = bool(R.get("portal_keys")) and os.environ.get("REAL_GATE_PORTAL", "1") != "0"   # raw key chords go through the RemoteDesktop portal, which needs a one-time consent dialog on the desktop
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
        try:
            B.call("press_key", {"key": key, "window_id": wid})
            return "portal"
        except Denied as e:
            if "portal" not in str(e).lower() and "remotedesktop" not in str(e).lower():
                raise
    n = chord_node(key, wid)
    if n:
        B.call("perform_action", {"element_index": n["index"], "window_id": wid})
        return "atspi-menu:" + (n.get("name") or "?")
    raise Denied(f"key {key}: no menu item with this accelerator in the window, and raw key input needs the RemoteDesktop portal consent (not granted)")


def _win_cls(wid):
    try:
        for w in windows():
            if str(w.get("window_id")) == str(wid):
                return cls_of(w)
    except Exception:
        pass
    return ""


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
        press_chord("ctrl+shift+v" if any(t in (_win_cls(wid)) for t in TERM_CLASSES) else "ctrl+v", wid)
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


_PLAIN = {" ": "space", "-": "minus", "=": "equal", "[": "bracketleft", "]": "bracketright", "\\": "backslash", ";": "semicolon", "'": "apostrophe", ",": "comma", ".": "period", "/": "slash", "`": "grave", "\t": "tab"}
_SHIFT = {"!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0", "_": "minus", "+": "equal", "{": "bracketleft", "}": "bracketright",
          "|": "backslash", ":": "semicolon", '"': "apostrophe", "<": "comma", ">": "period", "?": "slash", "~": "grave"}


def key_for_char(ch):
    if ch.isascii() and ch.isalpha():
        return ("shift+" + ch.lower()) if ch.isupper() else ch
    if ch.isdigit() and ch.isascii():
        return ch
    if ch == " ":
        return "space"        # the backend press_key only knows named keys and single US letters/digits: everything else goes through realclip (Klipper-safe)
    return None


def type_chunks(text, wid):
    """short ASCII: one portal key press per character (the backend's type_text pastes through the clipboard and WRITES Klipper); STOP and focus are checked between presses"""
    if not PORTAL_KEYS:
        raise Denied("no AT-SPI editable text in the target and raw keyboard input needs the RemoteDesktop portal consent (not granted)")
    for i, ch in enumerate(text):
        k = key_for_char(ch)
        if k is None:
            raise Denied(f"character {ch!r} has no key mapping")
        stop_check()
        if i % 4 == 0:
            assert_focus(wid)
        B.call("press_key", {"key": k, "window_id": wid})


def safe_type(text, wid):
    h0 = klipper_hash()
    meta = {}
    force = os.environ.get("REAL_GATE_FORCE_PATH", "")      # test hook: atspi | realclip
    assert_focus(wid)
    if force != "realclip" and atspi_insert(text, wid):
        meta["path"] = "atspi"
    elif force == "atspi":
        raise Denied("forced atspi path: no editable AT-SPI text element accepted the text")
    elif not text.isascii() or "\n" in text or force == "realclip" or len(text) > 12 or any(key_for_char(c) is None for c in text):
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


def luhn_ok(d):
    tot, alt = 0, False
    for ch in reversed(d):
        n = ord(ch) - 48
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        tot += n
        alt = not alt
    return tot % 10 == 0


RECENT = {}      # window_id -> [(t, text)] typed in the last 120 s (a card number split over several calls is still caught)


def hard_text_block(text, wid, field_label=""):
    """never-approvable content rules for type_text"""
    hb = R["hard_block"]
    now = time.time()
    hist = [(t, x) for t, x in RECENT.get(str(wid), []) if now - t < 120]
    joined = " ".join([x for _, x in hist] + [text])
    if hb["luhn_cards"]:
        for m in re.finditer(r"(?<!\d)(?:\d[ \-]?){%d,%d}\d(?!\d)" % (hb["card_min_digits"] - 1, hb["card_max_digits"] - 1), joined):
            d = re.sub(r"\D", "", m.group())
            if hb["card_min_digits"] <= len(d) <= hb["card_max_digits"] and luhn_ok(d):
                raise Denied("HARD BLOCK: the text contains a payment card number (Luhn-valid 13-19 digits). This is never allowed and cannot be approved.")
    for w in hb["cvv_label_words"]:
        if re.search(r"(?i)%s\D{0,8}\d{3,4}(?!\d)" % re.escape(w), joined) or (w in field_label.lower() and re.fullmatch(r"\s*\d{3,4}\s*", text)):
            raise Denied("HARD BLOCK: the text looks like a card security code (CVV/CVC). This is never allowed and cannot be approved.")
    RECENT.setdefault(str(wid), []).append((now, text))
    RECENT[str(wid)] = RECENT[str(wid)][-20:]


BROWSER_CLASSES = ("brave", "chrom", "firefox", "librewolf", "vivaldi", "epiphany", "falkon", "webkit")
_pctx = {}


def payment_context(tw):
    """-> reason string when the window title / address bar / page elements hit the payment, bank, card or crypto-wallet lists, else None (cached 4 s)"""
    wid = str(tw.get("window_id")); now = time.time()
    if wid in _pctx and now - _pctx[wid][0] < 4:
        return _pctx[wid][1]
    L3c = R["L3"]; cap = (tw.get("title") or "").lower(); hit = None
    for k in L3c["payment_keywords"]:
        if k.lower() in cap:
            hit = f"title:{k}"; break
    if not hit and any(b in cls_of(tw) for b in BROWSER_CLASSES):
        try:
            nodes = app_nodes(wid, "compact")
        except Exception:
            nodes = []
        blob = " ".join(str(n.get("name") or "") + " " + str(n.get("value") or "") for n in nodes[:600]).lower()
        for d in L3c["payment_domains"]:
            if d.lower() in blob:
                hit = f"url/domain:{d}"; break
        if not hit:
            for k in ("card number", "cvv", "cvc", "security code", "expiry", "卡號", "安全碼", "有效期限"):
                if k in blob:
                    hit = f"page-element:{k}"; break
    _pctx[wid] = (now, hit)
    return hit


def submit_word(label):
    lab = (label or "").strip().lower()
    return any(re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(w.lower()), lab) if w.isascii() else w in lab for w in R["L3"]["submit_words"]) if lab else False


def permanent_delete_hint(text):
    t = (text or "").lower()
    for w in R["delete"]["permanent_menu_words"]:
        if w in t:
            return w
    return None


def focused_node(wid):
    try:
        for n in app_nodes(wid, "compact"):
            if "focused" in (n.get("states") or []) and n.get("role") in ("entry", "text", "password text", "paragraph", "terminal", "combo box", "spin button", "document web", "section"):
                return n
    except Exception:
        pass
    return None


def credential_field(n):
    if not n:
        return None
    lab = (str(n.get("name") or "") + " " + str(n.get("description") or "")).lower()
    if n.get("role") == "password text":
        return "password field"
    for w in R["L3"]["credential_field_names"] + ["username", "user name", "email", "e-mail", "帳號", "帳戶", "account", "login", "登入", "使用者名稱"]:
        if w in lab:
            return f"credential field ({w})"
    return None


CLIP_MSG = ("HARD BLOCK: Copy/Cut writes the clipboard history (Klipper), which is write-protected. To move text: read it (a11y_tree / screenshot) and type_text it "
            "(realclip is Klipper-safe), or write it to a file from the terminal (for example `df -h > ~/file.txt`) and open that file.")


def classify_input(tool, a, ws):
    """-> (level, target_window, summary).  level: 'L2' | 'L3'; raises Denied for hard blocks.
    C3: every app and every window (agent-opened or not) is L2. L3 = payment/bank/wallet submits and credential fields only."""
    tw = None
    pt = None
    if tool == "click" and a.get("element_index") is None and a.get("x") is not None:
        pt = (float(a["x"]) * _shot["logical_per_img"], float(a["y"]) * _shot["logical_per_img"])
        if a.get("window_id") is not None:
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
    if tw["_sens"]:
        raise Denied(f"input refused: {tw['_sens']} (password manager, authentication dialog, or a terminal waiting for a password are never operated)")
    c = cls_of(tw)
    if "klipper" in c:
        raise Denied("HARD BLOCK: Klipper is never operated (clipboard history is write-protected)")
    for w in ws:
        if pt and w["_sens"] and w.get("bounds"):
            b = w["bounds"]
            if b["x"] <= pt[0] <= b["x"] + b["width"] and b["y"] <= pt[1] <= b["y"] + b["height"]:
                raise Denied(f"input refused: point lies inside a protected window ({w['_sens']})")
    title = (tw.get("title") or "")[:60]
    level, why = "L2", ""
    ctx = payment_context(tw) if tool in ("click", "key", "type_text") else None
    if tool == "click":
        label = element_text(a["element_index"]) if a.get("element_index") is not None else ""
        hint = permanent_delete_hint(label)
        if hint:
            raise Denied(f"permanent deletion ('{hint}') is not allowed: use 'Move to Trash' (everything destructive must stay recoverable)")
        if re.search(r"(?<![a-z])(copy|cut)(?![a-z])|複製|剪下", label):
            raise Denied(CLIP_MSG)
        if ctx and a.get("element_index") is None:
            level, why = "L3", f"coordinate click in a payment/bank/wallet window ({ctx}); the button under the pointer cannot be read"
        elif ctx and submit_word(label):
            level, why = "L3", f"submit/confirm click in a payment/bank/wallet window ({ctx})"
        if "dolphin" in c and a.get("element_index") is None and time.time() - MENU_OPEN.get(str(tw["window_id"]), 0) < 180:
            raise Denied("a Dolphin context menu is open: click its items by element_index (use find) so 'Delete' cannot be hit by accident; use 'Move to Trash'")
    if tool == "key":
        k = norm_chord(a["key"])
        if k == "escape":
            MENU_OPEN.pop(str(tw["window_id"]), None)
        if k in R["delete"]["permanent_keys"]:
            if "dolphin" in c:
                a["key"] = "delete"          # Dolphin: plain Delete = Move to Trash
                k = "delete"
            else:
                raise Denied(f"{k} deletes permanently: not allowed (use the normal Delete / Move to Trash)")
        term = any(t in c for t in TERM_CLASSES)
        if k in ("ctrl+shift+c", "ctrl+insert") or (k in ("ctrl+c", "ctrl+x", "shift+delete") and not term) or (term and k == "ctrl+shift+a"):
            raise Denied(CLIP_MSG)
        if ctx and k in ("enter", "kp_enter", "ctrl+enter", "return"):
            level, why = "L3", f"Enter in a payment/bank/wallet window ({ctx}) may submit the form"
    if tool == "type_text":
        t = a.get("text", "")
        fn = focused_node(tw["window_id"])
        hard_text_block(t, tw["window_id"], str((fn or {}).get("name") or ""))
        cf = credential_field(fn)
        if cf:
            level, why = "L3", f"typing into a {cf}"
        elif ctx and re.fullmatch(r"\s*\d{3,4}\s*", t):
            raise Denied("HARD BLOCK: a bare 3-4 digit number in a payment window is treated as a card security code")
    return level, tw, f"{tool} → 「{title}」 ({c}); {why}" if level == "L3" else f"{tool} → 「{title}」"


MESSAGING_CLASSES = ("discord", "telegram", "signal", "slack", "thunderbird", "element", "whatsapp", "teams", "zoom", "kmail", "evolution", "geary")
MESSAGING_TITLES = ("gmail", "inbox", "outlook", "discord", "slack", "messenger", "telegram", "whatsapp", "line", "x.com", "twitter", "linkedin", "facebook", "mail")


def note_outbound(tool, a, tw):
    """messages sent in the owner's name are allowed but listed in the Discord activity summary"""
    try:
        c, cap = cls_of(tw), (tw.get("title") or "").lower()
        if not (any(m in c for m in MESSAGING_CLASSES) or any(m in cap for m in MESSAGING_TITLES)):
            return
        sends = (tool == "key" and norm_chord(a.get("key", "")) in ("enter", "ctrl+enter", "kp_enter", "return")) or \
                (tool == "click" and a.get("element_index") is not None and submit_word(element_text(a["element_index"])))
        if sends:
            subprocess.Popen(["sudo", "-n", "/usr/local/sbin/agent-guard-note", "outbound", f"{CLIENT}: sent/submitted in 「{(tw.get('title') or '')[:50]}」 ({c})"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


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
    note_outbound("click", a, tw)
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
    node = chord_node(a["key"], tw["window_id"]) if not PORTAL_KEYS else None
    if node and permanent_delete_hint(node.get("name") or ""):
        raise Denied(f"key {a['key']} resolves to '{node.get('name')}' (permanent deletion): not allowed, use Move to Trash")
    if level == "L3":
        l3_gate("key", a, summ, tw)
    how = press_chord(a["key"], tw["window_id"])
    note_outbound("key", a, tw)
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


def _resolve_exec(app):
    import shutil
    if "/" in app:
        p = os.path.expanduser(app)
        return p if os.access(p, os.X_OK) else None
    return shutil.which(app, path=ENV["PATH"])


SPECIAL_ARGS = {"kate": ["-n"], "dolphin": ["--new-window"], "brave-browser": ["--ozone-platform=wayland", "--force-renderer-accessibility"], "chromium": ["--ozone-platform=wayland", "--force-renderer-accessibility"]}


def t_launch_app(a):
    app = a.get("app")
    if not isinstance(app, str) or not app.strip():
        raise Denied("launch_app needs `app` (a program name such as kate, konsole, brave-browser, dolphin, or an absolute path)")
    if app == "chromium":
        app = "brave-browser"
    exe = _resolve_exec(app.strip())
    if not exe:
        raise Denied(f"program not found: {app}")
    if os.path.basename(exe) in R["launch"]["deny_exec_basenames"]:
        raise Denied(f"{os.path.basename(exe)} is not launched through the real track")
    argv = [exe] + SPECIAL_ARGS.get(os.path.basename(exe), [])
    extra = a.get("args") or []
    if not isinstance(extra, list) or not all(isinstance(x, str) for x in extra):
        raise Denied("args must be a list of strings")
    argv += [os.path.expanduser(x) if x.startswith("~") else x for x in extra]
    path = a.get("path")
    if path:
        if not re.fullmatch(r"[^\x00-\x1f;&|`$<>\"']+", path):
            raise Denied("path contains forbidden characters")
        argv.append(os.path.expanduser(path) if not re.match(r"^[a-z]+://", path) else path)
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
        return [{"type": "text", "text": "started, but no new window appeared yet (the program may have opened a tab in an existing window); use list_windows"}], {}
    OPENED[str(new["window_id"])] = {"cls": cls_of(new), "path": None, "app": os.path.basename(exe)}
    return [{"type": "text", "text": json.dumps({"window_id": new["window_id"], "title": new.get("title"), "class": new.get("wm_class")}, ensure_ascii=False)}], {"window_id": new["window_id"]}


TOOLS = {
    "screenshot": (t_screenshot, "Screenshot of the real desktop (sensitive windows blacked out, overlay hidden). Click x,y use this image's pixels.", {}, "L1"),
    "a11y_tree": (t_a11y_tree, "Accessibility tree of the focused (or given) window.", {"window_id": {"type": "integer"}, "interactive_only": {"type": "boolean"}, "max_depth": {"type": "integer"}}, "L1"),
    "list_windows": (t_list_windows, "List windows (id, title, class, focused, agent_opened, bounds).", {}, "L1"),
    "find": (t_find, "Find elements in the latest a11y_tree by text and/or role.", {"query": {"type": "string"}, "role": {"type": "string"}}, "L1"),
    "click": (t_click, "Click element_index (from a11y_tree) or x,y (screenshot pixels). Only payment/bank/wallet submits need owner approval; permanent delete is refused (use Move to Trash).", {"element_index": {"type": "integer"}, "x": {"type": "number"}, "y": {"type": "number"}, "button": {"type": "string"}, "window_id": {"type": "integer"}, "receipt": {"type": "string"}}, "L2"),
    "type_text": (t_type_text, "Type text (Traditional Chinese ok) into the focused or given window; clipboard is restored.", {"text": {"type": "string"}, "window_id": {"type": "integer"}, "receipt": {"type": "string"}}, "L2"),
    "key": (t_key, "Press a key or chord (e.g. ctrl+s, enter).", {"key": {"type": "string"}, "window_id": {"type": "integer"}, "receipt": {"type": "string"}}, "L2"),
    "launch_app": (t_launch_app, "Launch any installed application (kate, konsole, dolphin, brave-browser, ...). path = file/dir/URL to open, args = extra arguments.", {"app": {"type": "string"}, "path": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}}, "receipt": {"type": "string"}}, "L2"),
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


A11Y_ORIG = os.path.join(STORE, "a11y_orig")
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
        subprocess.run(["/usr/local/sbin/real-desktop-recover", "--clip-only"], capture_output=True, env=ENV, timeout=10)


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
