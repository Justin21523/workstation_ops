s = open("real_gate.py").read()
a = s.index("def type_chunks(text, wid):"); b = s.index("def safe_type(text, wid):")
s = s[:a] + open("type_keys.txt").read() + s[b:]
old = '    elif not text.isascii() or "\\n" in text or force == "realclip":'
assert s.count(old) == 1
s = s.replace(old, '    elif not text.isascii() or "\\n" in text or force == "realclip" or len(text) > 12 or any(key_for_char(c) is None for c in text):')
open("real_gate.py", "w").write(s)
