"""builds real_gate.py (C3) from the C2 baseline by exact replacements (every replacement must match exactly once)"""
import re
s = open("real_gate_c2_baseline.py").read()
def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (s.count(old), old[:70])
    s = s.replace(old, new)

# ---- 1. config from the root-owned policy
a = s.index('HERE = os.path.dirname(os.path.abspath(__file__))'); b = s.index('NOTIFY = os.environ.get')
s = s[:a] + '''HERE = "/mnt/c/ai_tools/real-desktop"          # backend (node_modules), realclip and overlay stay here; the gate itself runs from /usr/local/lib/agent-guard (root-owned)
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
       "audit_dir": POL["paths"]["audit_dir"], "store": POL["paths"]["gate_store"], "overlay_text": R["overlay_text"], "discord": {"reactions": ["\\u2705", "\\u274c"], "poll_s": 3}}
TEST_DIR = os.path.realpath(os.path.expanduser(CFG["test_dir"]))
CLIENT = sys.argv[sys.argv.index("--client") + 1] if "--client" in sys.argv else "unknown"
ROOT_STOP = POL["paths"]["stop_flag"]         # written by root only (agent-guard-stop); the legacy user flag is honoured too
STORE = CFG["store"]
STOP = os.path.join(STORE, "STOP")
TTL = int(os.environ.get("REAL_RECEIPT_TTL_S", CFG["receipt_ttl_s"]))
''' + s[b:]
rep('''    if os.path.exists(STOP):
        raise Denied("STOP flag is set (real-desktop-kill); every real_* call is refused until `real-desktop-kill --clear`")''',
    '''    if os.path.exists(ROOT_STOP) or os.path.exists(STOP):
        raise Denied("STOP flag is set (agent-kill); every real_* call is refused until the owner runs `agent-kill --clear`")''')
rep('os.path.join(os.path.dirname(STOP), "input_events.log")', 'os.path.join(STORE, "input_events.log")')
rep('A11Y_ORIG = os.path.join(os.path.dirname(STOP), "a11y_orig")', 'A11Y_ORIG = os.path.join(STORE, "a11y_orig")')
rep('os.path.join(HERE, "real-desktop-recover")', '"/usr/local/sbin/real-desktop-recover"')

# ---- 2. audit also to journald; digits never logged in clear
rep('''            fh.flush()
            fcntl.flock(fh, fcntl.LOCK_UN)
''', '''            fh.flush()
            fcntl.flock(fh, fcntl.LOCK_UN)
    try:
        subprocess.Popen(["logger", "-t", "agent-guard", "-p", "authpriv.info", "--", "real_gate " + json.dumps({k: v for k, v in rec.items() if k != "prev"}, ensure_ascii=False)[:1500]],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
''')
rep('''"head": v[:60]}''', '''"head": re.sub(r"\\d{5,}", "***", v[:60])}''')

# ---- 3. sensitive = password managers, auth dialogs, terminals at a password prompt (echo off)
a = s.index("def sensitive_reason(w, tab):"); b = s.index("def scan():")
s = s[:a] + '''TERM_CLASSES = [c.lower() for c in R["terminals"]["classes"]]


def tty_password_prompt(pid, tab):
    """a terminal tab waits for a password when its pty is in canonical mode with echo OFF (sudo, su, passwd, ssh, gpg ... all do this)"""
    kids, todo, ptys = {}, [pid], set()
    for p, (pp, c) in tab.items():
        kids.setdefault(pp, []).append(p)
    seen = 0
    while todo and seen < 400:
        x = todo.pop(); seen += 1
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
        if re.search(r"(?<!\\S)-echo(?!\\S)", o) and not re.search(r"(?<!\\S)-icanon(?!\\S)", o):
            return t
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


''' + s[b:]

# ---- 4. policy helpers + new classify_input
a = s.index("def classify_input(tool, a, ws):"); b = s.index("# ---------------------------------------------------------------- tools")
s = s[:a] + r'''def luhn_ok(d):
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


''' + s[b:]

# ---- 5. keys: portal first, AT-SPI menu as fallback
rep('PORTAL_KEYS = os.environ.get("REAL_GATE_PORTAL") == "1"', 'PORTAL_KEYS = bool(R.get("portal_keys")) and os.environ.get("REAL_GATE_PORTAL", "1") != "0"')
rep('''    if PORTAL_KEYS:
        B.call("press_key", {"key": key, "window_id": wid})
        return "portal"
    n = chord_node(key, wid)''', '''    if PORTAL_KEYS:
        try:
            B.call("press_key", {"key": key, "window_id": wid})
            return "portal"
        except Denied as e:
            if "portal" not in str(e).lower() and "remotedesktop" not in str(e).lower():
                raise
    n = chord_node(key, wid)''')
rep('''    if level != "L3" and not PORTAL_KEYS:
        # whatever the spelling of the chord: if it resolves to a destructive menu item it is L3 (closes alias / split-step bypasses)
        node = chord_node(a["key"], tw["window_id"])
        if node and DESTRUCTIVE_MENU.search(node.get("name") or ""):
            level, summ = "L3", f"{summ}; the chord resolves to the destructive menu item '{node.get('name')}'"''',
    '''    node = chord_node(a["key"], tw["window_id"]) if not PORTAL_KEYS else None
    if node and permanent_delete_hint(node.get("name") or ""):
        raise Denied(f"key {a['key']} resolves to '{node.get('name')}' (permanent deletion): not allowed, use Move to Trash")''')
# terminals paste with ctrl+shift+v
rep('press_chord("ctrl+v", wid)', 'press_chord("ctrl+shift+v" if any(t in (_win_cls(wid)) for t in TERM_CLASSES) else "ctrl+v", wid)')
rep("def realclip_paste(text, wid):", '''def _win_cls(wid):
    try:
        for w in windows():
            if str(w.get("window_id")) == str(wid):
                return cls_of(w)
    except Exception:
        pass
    return ""


def realclip_paste(text, wid):''')

# ---- 6. outbound note after click/key/type
rep('''    B.call("click", args)
    wk = str(tw["window_id"])''', '''    B.call("click", args)
    note_outbound("click", a, tw)
    wk = str(tw["window_id"])''')
rep('''    how = press_chord(a["key"], tw["window_id"])''', '''    how = press_chord(a["key"], tw["window_id"])
    note_outbound("key", a, tw)''')

# ---- 7. launch_app: any application
a = s.index("def t_launch_app(a):"); b = s.index("TOOLS = {")
s = s[:a] + '''def _resolve_exec(app):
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
        if not re.fullmatch(r"[^\\x00-\\x1f;&|`$<>\\"']+", path):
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


''' + s[b:]
rep('''"launch_app": (t_launch_app, "Launch kate, kwrite, dolphin (dirs) or chromium (test profile); path must be inside ~/agent_real_test.", {"app": {"type": "string"}, "path": {"type": "string"}, "receipt": {"type": "string"}}, "L2"),''',
    '''"launch_app": (t_launch_app, "Launch any installed application (kate, konsole, dolphin, brave-browser, ...). path = file/dir/URL to open, args = extra arguments.", {"app": {"type": "string"}, "path": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}}, "receipt": {"type": "string"}}, "L2"),''')
rep('Send/delete/system buttons need owner approval.', 'Only payment/bank/wallet submits need owner approval; permanent delete is refused (use Move to Trash).')
s = s.replace("No shell, no dbus_call, no arbitrary launch.", "C3: arbitrary apps and terminals are allowed; hard blocks (card numbers, CVV, password managers, Klipper, password prompts) and L3 (payment submits, credential fields) come from /etc/agent-guard/policy.json.")
open("real_gate.py", "w").write(s)
print("built", len(s))
