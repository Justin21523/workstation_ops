s = open("real_gate.py").read()
a = s.index("def type_chunks(text, wid):"); b = s.index("def safe_type(text, wid):")
s = s[:a] + open("type_keys.txt").read() + s[b:]
old = '    elif not text.isascii() or "\\n" in text or force == "realclip":'
assert s.count(old) == 1
s = s.replace(old, '    elif not text.isascii() or "\\n" in text or force == "realclip" or len(text) > 12 or any(key_for_char(c) is None for c in text):')
open("real_gate.py", "w").write(s)

s = open("real_gate.py").read()
old = """        if ctx and k in ("enter", "kp_enter", "ctrl+enter", "return"):"""
new = """        term = any(t in c for t in TERM_CLASSES)
        if k in ("ctrl+shift+c", "ctrl+insert") or (k in ("ctrl+c", "ctrl+x", "shift+delete") and not term) or (term and k == "ctrl+shift+a"):
            raise Denied(CLIP_MSG)
        if ctx and k in ("enter", "kp_enter", "ctrl+enter", "return"):"""
assert s.count(old) == 1; s = s.replace(old, new)
old = """        if ctx and a.get("element_index") is None:
            level, why = "L3", f"coordinate click in a payment"""
new = """        if re.search(r"(?<![a-z])(copy|cut)(?![a-z])|複製|剪下", label):
            raise Denied(CLIP_MSG)
        if ctx and a.get("element_index") is None:
            level, why = "L3", f"coordinate click in a payment"""
assert s.count(old) == 1; s = s.replace(old, new)
old = "def classify_input(tool, a, ws):"
new = """CLIP_MSG = ("HARD BLOCK: Copy/Cut writes the clipboard history (Klipper), which is write-protected. To move text: read it (a11y_tree / screenshot) and type_text it "
            "(realclip is Klipper-safe), or write it to a file from the terminal (for example `df -h > ~/file.txt`) and open that file.")


def classify_input(tool, a, ws):"""
assert s.count(old) == 1; s = s.replace(old, new)
open("real_gate.py", "w").write(s)

s = open("real_gate.py").read()
old = """    audit({"event": "klipper_hash_changed_STOP", "before": h0[:16], "after": h1[:16], "why": why})"""
new = """    try:   # the brake must not be removable by an agent: also set the ROOT flag (only the owner's password clears it)
        subprocess.run(["sudo", "-n", "/usr/local/sbin/agent-guard-stop", "klipper-guard"], capture_output=True, timeout=10)
    except Exception:
        pass
    audit({"event": "klipper_hash_changed_STOP", "before": h0[:16], "after": h1[:16], "why": why})"""
assert s.count(old) == 1; open("real_gate.py", "w").write(s.replace(old, new))

s = open("real_gate.py").read()
old = """    kids, todo, ptys = {}, [pid], set()"""
new = """    kids, todo, ptys, comms = {}, [pid], set(), set()"""
assert s.count(old) == 1; s = s.replace(old, new)
old = """        x = todo.pop(); seen += 1
        try:
            fd0 = os.readlink"""
new = """        x = todo.pop(); seen += 1
        comms.add(tab.get(x, (0, ""))[1])
        try:
            fd0 = os.readlink"""
assert s.count(old) == 1; s = s.replace(old, new)
old = """        if re.search(r"(?<!\\S)-echo(?!\\S)", o) and not re.search(r"(?<!\\S)-icanon(?!\\S)", o):
            return t"""
new = """        if re.search(r"(?<!\\S)-echo(?!\\S)", o) and (not re.search(r"(?<!\\S)-icanon(?!\\S)", o) or (comms & PROMPT_PROGS)):
            return t   # sudo/su/ssh ... read the password in raw mode (-icanon -echo); a plain shell line editor is -icanon -echo too, so those need a prompting program below the terminal"""
assert s.count(old) == 1, s.count(old); s = s.replace(old, new)
old = "def tty_password_prompt(pid, tab):"
new = """PROMPT_PROGS = {"sudo", "sudo-rs", "su", "doas", "pkexec", "ssh", "passwd", "gpg", "gpg2", "gpg-agent", "pinentry", "kinit", "openssl", "mysql", "psql", "sshpass", "ssh-add", "cryptsetup", "mount.cifs", "git-credential", "unlock", "bw", "op"}


def tty_password_prompt(pid, tab):"""
assert s.count(old) == 1; s = s.replace(old, new)
open("real_gate.py", "w").write(s)

s = open("real_gate.py").read()
old = """    rec["decider"] = o.get("user")
    return {"approve": "approve", "deny": "deny"}.get(o.get("decision"), "deny")"""
new = """    rec["decider"] = o.get("user")
    d = {"approve": "approve", "deny": "deny"}.get(o.get("decision"), "deny")
    if d == "approve":   # the decision file is writable by the agent's own uid: an approval only counts when the real Discord card says so too
        try:
            pj = json.load(open(os.path.join(W2Q, "posted", rec["id"] + ".json")))
            m = _discord("GET", f"/channels/{pj['channel_id']}/messages/{pj['message_id']}")
            body = m.get("content", "")
            ok = (rec["id"] in body and rec["ahash"][:16] in body and body.rstrip().endswith("Approved (once)")
                  and (m.get("author") or {}).get("bot") is True)
        except Exception as e:
            audit({"event": "w2_card_verify_error", "pending": rec["id"], "error": str(e)[:120]})
            ok = False
        if not ok:
            audit({"event": "w2_approval_not_confirmed_by_card", "pending": rec["id"]})
            return "deny"
    return d"""
assert s.count(old) == 1; s = s.replace(old, new)
open("real_gate.py", "w").write(s)

s = open("real_gate.py").read()
old = """        try:
            pj = json.load(open(os.path.join(W2Q, "posted", rec["id"] + ".json")))
            m = _discord("GET", f"/channels/{pj['channel_id']}/messages/{pj['message_id']}")
            body = m.get("content", "")
            ok = (rec["id"] in body and rec["ahash"][:16] in body and body.rstrip().endswith("Approved (once)")
                  and (m.get("author") or {}).get("bot") is True)
        except Exception as e:"""
new = """        try:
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
        except Exception as e:"""
assert s.count(old) == 1; open("real_gate.py", "w").write(s.replace(old, new))

s = open("real_gate.py").read()
old = 'REALCLIP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "realclip", "target", "release", "realclip")'
new = 'REALCLIP = os.path.join(HERE, "realclip", "target", "release", "realclip")'
assert s.count(old) == 1; open("real_gate.py", "w").write(s.replace(old, new))

s = open("real_gate.py").read()
old = """        with open(path, "ab+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.seek(0)
            lines = [l for l in fh.read().split(b"\\n") if l.strip()]
            prev = hashlib.sha256(lines[-1]).hexdigest() if lines else _last_line_sha(d)"""
new = """        with open(path, "ab") as fh:     # C3: write side is a pure O_APPEND fd (the audit file is chattr +a); the chain tail is read through a separate read-only fd
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                with open(path, "rb") as rf:
                    lines = [l for l in rf.read().split(b"\\n") if l.strip()]
            except OSError:
                lines = []
            prev = hashlib.sha256(lines[-1]).hexdigest() if lines else _last_line_sha(d)"""
assert s.count(old) == 1, s.count(old); open("real_gate.py", "w").write(s.replace(old, new))
