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
