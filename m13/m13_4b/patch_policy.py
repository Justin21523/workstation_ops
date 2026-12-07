p='/mnt/c/ai_projects/workstation_ops/m13/m13_4b/policy_new.py'; s=open(p).read()
def rep(a,b,n=1):
    global s
    assert s.count(a)==n,(a,s.count(a))
    s=s.replace(a,b)
# A7: forbidden commands only in command position; writes to /etc refused even inside wrappers
rep('''FORBIDDEN_TEXT = re.compile(r"(^|[\\s;&|(`/])(chattr|setfattr|setfacl|umount)(\\s|$)|(^|[;&|(`]\\s*|\\b(sudo|pkexec|doas)\\s+(-\\S+\\s+)*)mount(\\s|$)")''',
'''FORBIDDEN_TEXT = re.compile(r"(^|[\\n;&|(`'\\"]\\s*|\\b(sudo|pkexec|doas|xargs|-exec|-execdir)\\s+(-\\S+\\s+)*)(/\\S*/)?"
                            r"(chattr|setfattr|setfacl|mount|umount)(\\s|$)")
ETC_WRITE = re.compile(r"(>>?\\s*['\\"]?/etc/|\\b(tee|rm|mv|truncate|shred|ln|install|chmod|chown)\\b[^|;&\\n]*\\s['\\"]?/etc/"
                       r"|\\bof=/etc/|\\bsed\\s+(-\\S+\\s+)*-i[^|;&\\n]*/etc/|\\bcp\\b[^|;&\\n]*\\s/etc/\\S*\\s*($|[;&|'\\"\\n]))")''')
rep('OPAQUE_OK = {"echo", "printf", "true", "false", ":"}     # may receive unknown values: they only print',
    'OPAQUE_OK = {"echo", "printf", "true", "false", ":", "ls", "stat", "du", "basename", "dirname"}   # print names only\n'
    'PLAIN_VARS = {"USER", "PWD", "SHELL", "LANG", "HOSTNAME", "LOGNAME", "OLDPWD", "RANDOM", "SECONDS", "PIPESTATUS"}')
rep('self.python = False\n        self.commands = 0','self.python = 0')
rep('''             "socket", "importlib", "ctypes", "shutil", "sys", "open_code", "attrgetter", "methodcaller"}''',
'''             "socket", "importlib", "ctypes", "shutil", "sys", "open_code", "attrgetter", "methodcaller", "os", "io",
             "codecs", "posix", "pickle", "shlex", "runpy", "pty", "signal", "FileIO", "breakpoint", "executemany"}
CALL_ONLY = {"write_text", "write_bytes", "touch", "mkdir", "makedirs", "replace", "remove", "open", "connect",
             "read_text", "read_bytes", "execute"}''')
rep('''    broad = any(s and len(s) < 400 and "\\n" not in s and (s in ("/", "~") or s.startswith(("/", "~")))
                and holds_secrets(real(s)) for s in strings)
''','''    broad = any(s and len(s) < 400 and "\\n" not in s and (s.startswith(("/", "~")) and holds_secrets(real(s))
                                                         or ".." in s.split("/")) for s in strings) \\
        or any(isinstance(n, ast.Attribute) and n.attr in ("home", "cwd", "getcwd", "parent", "parents") for n in ast.walk(tree)) \\
        or any(isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("expanduser", "expandvars") and n.args
               and not isinstance(n.args[0], ast.Constant) for n in ast.walk(tree))
''')
rep('''            base = node.value
            if isinstance(base''','''            base = node.value
            if node.attr in CALL_ONLY and not (isinstance(parents.get(node), ast.Call) and parents[node].func is node):
                return refuse(f"把 .{node.attr} 當值傳遞")
            if isinstance(base''')
rep('''            elif name == "open":
                return refuse("使用 .open()")''','''            elif name == "open":
                return refuse("使用 .open()")
            elif name == "execute" and "sqlite3" in modules.values():
                sql = literal(node.args[0]) if node.args else None
                if sql is None or ";" in sql.rstrip().rstrip(";") or not re.match(r"(?is)^\\s*(select|with|explain|pragma\\s+table_info)", sql):
                    return refuse("SQL 需是字面的單一查詢語句")''')
rep('''        elif cmd == "printf" and "-v" in args:''','''        elif cmd in ("test", "[") and any("[" in a and "$" in a for a in args):
            verdict = "test 的陣列索引會執行指令"
        elif cmd == "jq" and any(re.search(r"\\benv\\b|\\$ENV", a) for a in args):
            return "deny", "jq 讀取環境變數"
        elif cmd == "printf" and "-v" in args:''')
rep('''                if a in ("-o", "--output"):
                    output = args[i + 1] if i + 1 < len(args) else ""
                elif a.startswith("--output="):
                    output = a.split("=", 1)[1]
                elif a.startswith("-o") and len(a) > 2:
                    output = a[2:]
                elif a.startswith("--compress-program"):''','''                m = re.match(r"^-[bdfghiMnRrsuVzcCm]*o(.*)$", a)
                if m:
                    output = m.group(1) or (args[i + 1] if i + 1 < len(args) else "")
                elif a.startswith("--o"):
                    output = a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else "")
                elif a.startswith("--co"):''')
rep('''                p = link_path(t, base)
                if''','''                p = real(t, base) if t.endswith("/") else link_path(t, base)
                if''')
rep('''                for s in sources or [link_path(src, base)]:''','''                for s in sources or [real(src, base) if src.endswith("/") else link_path(src, base)]:''')
rep('checks.append(zone_write(final))','checks.append(zone_write(os.path.realpath(final)))',2)
rep('ctx.python = True','ctx.python += 1')
rep('''        if kind == "var":
            got = ctx.env.get(value)
        else:
            inner = _run_shell(value, Ctx(ctx.cwd, ctx.env, read_only=True), depth + 1)
            results.append(inner)
            got = None''','''        if kind == "var":
            got = ctx.env.get(value)
            if value not in ctx.env and value not in PLAIN_VARS:
                secret = re.search(r"(?i)key|token|secret|passw|cred|auth", value)
                results.append(("deny" if secret else "w2", f"讀取本指令未設定的變數 ${value}"))
        else:
            sub = Ctx(ctx.cwd, ctx.env, read_only=True)
            results.append(_run_shell(value, sub, depth + 1))
            ctx.python += sub.python
            got = None''')
rep('''    ctx.commands += 1
    base''','''    base''')
rep('''    if opaque and base not in OPAQUE_OK:''','''    unsafe_printf = base == "printf" and (len(words) < 2 or "\\0" in words[1] or words[1].startswith("-"))
    if opaque and (base not in OPAQUE_OK or unsafe_printf):''')
rep('''    results.append(classify_simple(words, ctx))''','''    results.append(classify_simple([w.replace("\\0", "_opaque_") for w in words], ctx))''')
rep('''        if PROTECTED_TEXT.search(command):
            return "deny", f"無法解析（{exc}）且提到保護路徑"''','''        if PROTECTED_TEXT.search(command.replace("/etc/", " ")) or ETC_WRITE.search(command):
            return "deny", f"無法解析（{exc}）且提到保護路徑"''')
rep('''    if tier == "auto" and ctx.python and (ctx.wrote or ctx.commands > 2):
        return "w2", "執行腳本的同一行還有其他寫入或指令"''','''    if tier == "auto" and ctx.python and (ctx.wrote or ctx.python > 1):
        return "w2", "執行腳本的同一行還有寫入或另一支腳本"''')
rep('''    if tier == "w2" and PROTECTED_TEXT''','''    if tier != "auto" and ETC_WRITE.search(command):
        return "deny", "修改 /etc"
    if tier == "w2" and PROTECTED_TEXT''')
open(p,'w').write(s)
print("patched")
