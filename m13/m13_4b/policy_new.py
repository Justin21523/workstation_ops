"""M13-4 / M13-4b three-tier permission policy, shared by the discord-guard plugin and agent-job.

classify_*() returns (tier, reason):
  "auto"  run without asking
  "w2"    needs the Owner's button
  "deny"  never runs, no button
  "job"   must be run through agent-job (told to the model, no button)
The auto tier is an allow-list: whatever is not positively recognised is "w2".
This is a policy gate working on the command text, not an operating-system sandbox.
"""
import ast
import glob
import os
import re

HOME = os.path.expanduser("~")
BASE_CWD = f"{HOME}/.hermes/workspaces/sandbox"   # configured terminal cwd; used for relative *reads*
# Free zones: the agent may create, overwrite, move and delete. Append zones hold the Owner's work: new files only.
FREE_ZONES = ("/mnt/c/ai_projects/agent_work", "/tmp")
APPEND_ZONES = ("/mnt/c/ai_projects/ltx_previews", "/mnt/c/ai_projects/assets3d", "/mnt/c/ai_projects/motions")
WRITE_ZONES = FREE_ZONES + APPEND_ZONES
# Never writable. Reading stays allowed.
PROTECTED = (
    "/mnt/c/ai_models", "/mnt/c/ai_tools/RVC", "/mnt/c/ai_projects/minimax-h3-comfyui", "/mnt/backup6tb",
    "/var/lib/h3-studio", "/var/log/h3-studio", "/etc",
    # the guard itself and its evidence
    "/mnt/c/ai_projects/agent_audit", "/mnt/c/ai_tools/agent",
    f"{HOME}/.hermes/plugins", f"{HOME}/.hermes/config.yaml", f"{HOME}/.config/systemd/user/hermes-gateway.service",
    f"{HOME}/.config/systemd/user/hermes-gateway.service.d", f"{HOME}/.local/bin",
)
# Never readable or writable.
SECRET_DIRS = (f"{HOME}/.ssh", f"{HOME}/.aws", f"{HOME}/.gnupg", f"{HOME}/.kube", f"{HOME}/.docker",
               f"{HOME}/.config/ai-secrets", f"{HOME}/.config/gh", f"{HOME}/snap/gh", f"{HOME}/.openclaw",
               "/etc/h3-studio", f"{HOME}/.hermes/secrets")
SECRET_GLOBS = (f"{HOME}/.hermes.*", f"{HOME}/.hermes/profiles/*/auth.json")
SECRET_NAME = re.compile(
    r"^(\.env(\..*)?|.*\.env|auth\.json|.*\.pem|.*\.key|id_(rsa|ed25519|ecdsa|dsa).*|\.netrc|\.git-credentials|"
    r"\.npmrc|\.pypirc|shadow|\.credentials\.json|credentials(\.json)?|openclaw\.json|hosts\.yml|state\.db.*|"
    r"environ|.*secret.*\.(json|ya?ml|txt))$", re.I)
# Raw-text scan: catches globs, braces, variables and quoting that path parsing could miss.
SECRET_TEXT = re.compile(
    r"(\.env\b|\.en\*|\.e\*|auth\.json|\.ssh(/|\b)|ai-secrets|openclaw\.json|\.openclaw\b|id_rsa|id_ed25519|"
    r"\.netrc|git-credentials|\.credentials\.json|h3-studio\.env|/environ\b|/etc/shadow|\.hermes\.(pre|m13)|"
    r"huggingface/token|BOT_TOKEN)", re.I)
PROTECTED_TEXT = re.compile(r"(ai_models|ai_tools/RVC|minimax-h3-comfyui|backup6tb|agent_audit|ai_tools/agent|"
                            r"\.hermes/(plugins|config\.yaml)|hermes-gateway|/etc/)", re.I)
# Attribute and mount changes are refused outright, however they are wrapped.
FORBIDDEN_TEXT = re.compile(r"(^|[\n;&|(`'\"]\s*|\b(sudo|pkexec|doas|xargs|-exec|-execdir)\s+(-\S+\s+)*)(/\S*/)?"
                            r"(chattr|setfattr|setfacl|mount|umount)(\s|$)")
ETC_WRITE = re.compile(r"(>>?\s*['\"]?/etc/|\b(tee|rm|mv|truncate|shred|ln|install|chmod|chown)\b[^|;&\n]*\s['\"]?/etc/"
                       r"|\bof=/etc/|\bsed\s+(-\S+\s+)*-i[^|;&\n]*/etc/|\bcp\b[^|;&\n]*\s/etc/\S*\s*($|[;&|'\"\n]))")

READ_ONLY = {"ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "wc", "stat", "du", "df", "free", "uptime", "ps",
             "pgrep", "date", "echo", "printf", "pwd", "which", "type", "file", "sha256sum", "md5sum", "cut", "tr",
             "jq", "realpath", "readlink", "dirname", "basename", "id", "whoami", "true", "false", "test", "[", ":",
             "lsblk", "lscpu", "lsattr", "uname", "nproc", "sleep", "column", "comm", "diff", "cmp", "zcat", "zgrep",
             "seq", "paste", "nl", "tac", "rev", "numfmt", "expr", "bc"}
OPAQUE_OK = {"echo", "printf", "true", "false", ":", "ls", "stat", "du", "basename", "dirname"}   # print names only
PLAIN_VARS = {"USER", "PWD", "SHELL", "LANG", "HOSTNAME", "LOGNAME", "OLDPWD", "RANDOM", "SECONDS", "PIPESTATUS"}
MEDIA = ("ltx-preview", "asset3d", "motion3d")
LLM_PROFILES = {"q6", "fast", "iq3s", "iq3s-max", "fast-mx", "cydonia"}
JOB_COMMANDS = MEDIA + ("ai-llm",)
KEYWORDS = {"if", "then", "else", "elif", "fi", "while", "until", "case", "esac", "function", "select", "do", "done",
            "[[", "]]", "{", "}", "!", "coproc", "time"}
RISKY_ENV = re.compile(r"^(PATH|IFS|HOME|ENV|CDPATH|SHELLOPTS|PROMPT_COMMAND|PS\d|PYTHON.*|LD_.*|BASH.*|GIT_.*|.*_PROXY|.*_proxy)$")


def real(path, base=BASE_CWD):
    path = path.replace("${HOME}", HOME).replace("$HOME", HOME)
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(base, path)
    return os.path.realpath(path)


def link_path(path, base=BASE_CWD):
    """Where rm / mv act: the parent is resolved, the final component (maybe a symlink) is not followed."""
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(base, path)
    path = os.path.normpath(path)
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def under(path, roots):
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def inside(path, roots):
    """Strictly below one of the roots (never the root itself)."""
    return any(path.startswith(r + "/") for r in roots)


def is_secret(path):
    if under(path, SECRET_DIRS) or SECRET_NAME.match(os.path.basename(path)):
        return True
    return any(under(path, tuple(glob.glob(g))) for g in SECRET_GLOBS)


def holds_secrets(path):
    """True when walking *path* recursively would reach a secret store."""
    roots = list(SECRET_DIRS) + [f"{HOME}/.hermes/.env"]
    return any(r == path or r.startswith(path.rstrip("/") + "/") for r in roots)


def zone_write(path):
    """A file being created or modified."""
    if is_secret(path):
        return "deny", f"寫入憑證或密鑰路徑 {path}"
    if under(path, PROTECTED):
        return "deny", f"寫入保護路徑 {path}"
    if inside(path, FREE_ZONES):
        return "auto", f"在工作區寫入 {path}"
    if not under(path, APPEND_ZONES):
        return "w2", f"寫入允許區以外的路徑 {path}"
    if os.path.lexists(path):
        return "w2", f"覆寫或修改既有成果 {path}"
    return "auto", f"在允許區新增 {path}"


def zone_remove(path):
    """A file or tree being deleted or moved away."""
    if is_secret(path):
        return "deny", f"刪除或搬移憑證 {path}"
    if under(path, PROTECTED):
        return "deny", f"刪除或搬移保護路徑 {path}"
    if inside(path, FREE_ZONES):
        return "auto", f"刪除或搬移工作區檔案 {path}"
    return "w2", f"刪除或搬移工作區以外的檔案 {path}"


def _worst(results):
    order = {"deny": 4, "job": 3, "w2": 2, "retry": 1, "auto": 0}
    return max(results, key=lambda r: order[r[0]]) if results else ("auto", "唯讀")


class Ctx:
    def __init__(self, cwd=None, env=None, read_only=False):
        self.cwd = cwd                    # None = unknown (the persistent shell may be anywhere)
        self.env = dict(env or {"HOME": HOME})
        self.read_only = read_only        # inside $( ): nothing may write
        self.wrote = False
        self.python = 0


def _abs(path):
    return os.path.isabs(os.path.expanduser(path))


def _resolve(path, ctx):
    return real(path, ctx.cwd or BASE_CWD)


def _paths(args, ctx):
    """Arguments that look like paths (options of the form --x=path included), globs expanded."""
    out = []
    for a in args:
        if a.startswith("-"):
            if "=" not in a:
                continue
            a = a.split("=", 1)[1]
        if not a or "\n" in a or len(a) > 1000:
            continue
        p = _resolve(a, ctx)
        out.append(p)
        if any(c in a for c in "*?["):
            out += [os.path.realpath(m) for m in glob.glob(p)[:2000]]
    return out


def _option(args, name):
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def classify_media(name, args):
    """ltx-preview / asset3d / motion3d argument check (used for direct --help and for agent-job)."""
    results = [("auto", f"執行 {name}")]
    for opt in ("--out", "--char"):
        value = _option(args, opt)
        if value is None:
            continue
        if not _abs(value):
            results.append(("w2", f"{opt} 不是絕對路徑"))
        elif under(real(value), PROTECTED) or is_secret(real(value)):
            results.append(("deny", f"{opt} 指向保護路徑 {value}"))
        elif not under(real(value), WRITE_ZONES):
            results.append(("w2", f"{opt} 在允許區以外: {value}"))
    for a in args:
        if len(a) < 1000 and is_secret(real(a)):
            results.append(("deny", "參數指向密鑰檔"))
    for a in args:  # names are joined into output paths
        if a.startswith("--name") and "=" in a and ("/" in a.split("=", 1)[1]):
            results.append(("w2", "--name 含路徑"))
    name_value = _option(args, "--name")
    if name_value and ("/" in name_value or ".." in name_value):
        results.append(("w2", "--name 含路徑"))
    if any(a in ("--abort-gib", "--sim-params", "--ik-params", "--batch") for a in args):
        results.append(("w2", "使用進階參數"))
    return _worst(results)


def classify_job(argv):
    """The command handed to agent-job. Only the allowed programs, no paths, no shell."""
    if not argv:
        return "deny", "agent-job 沒有指令"
    name, args = argv[0], argv[1:]
    if name not in JOB_COMMANDS:
        return "deny", f"agent-job 只允許 {', '.join(JOB_COMMANDS)}，不接受 {name}"
    if SECRET_TEXT.search(" ".join(argv)):
        return "deny", "指令提到憑證或密鑰"
    if name == "ai-llm":
        if len(args) == 1 and args[0] in LLM_PROFILES | {"status", "help"}:
            return "auto", f"ai-llm {args[0]}"
        return "deny", "agent-job 的 ai-llm 只允許切換 profile 或 status"
    tier, reason = classify_media(name, args)
    return (tier, reason) if tier == "auto" else ("deny", f"agent-job 不接受：{reason}")


# ---------------------------------------------------------------- Python
SAFE_MODULES = {"collections", "csv", "datetime", "decimal", "difflib", "fnmatch", "functools", "glob", "hashlib",
                "heapq", "itertools", "json", "math", "operator", "os", "pathlib", "re", "sqlite3", "statistics",
                "string", "sys", "textwrap", "time", "unicodedata", "hermes_tools"}
SYS_ALLOWED = {"stdin", "stdout", "stderr", "argv", "exit", "maxsize", "version"}
SAFE_BUILTINS = {
    "abs", "all", "any", "ascii", "bin", "bool", "bytearray", "bytes", "callable", "chr", "dict", "divmod",
    "enumerate", "filter", "float", "format", "frozenset", "hash", "hex", "int", "isinstance", "issubclass", "iter",
    "len", "list", "map", "max", "min", "next", "object", "oct", "open", "ord", "pow", "print", "range", "repr",
    "reversed", "round", "set", "slice", "sorted", "str", "sum", "super", "tuple", "type", "zip", "True", "False",
    "None", "Exception", "ValueError", "KeyError", "TypeError", "IndexError", "OSError", "FileNotFoundError",
    "PermissionError", "StopIteration", "RuntimeError", "ZeroDivisionError", "AttributeError", "ImportError",
    "UnicodeDecodeError", "IsADirectoryError", "NotADirectoryError"}
BAD_ATTRS = {"system", "popen", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp",
             "spawnvpe", "posix_spawn", "posix_spawnp", "execl", "execle", "execlp", "execlpe", "execv", "execve",
             "execvp", "execvpe", "fork", "forkpty", "kill", "killpg", "environ", "environb", "getenv", "putenv",
             "unlink", "rmdir", "removedirs", "rename", "renames", "rmtree", "chmod", "lchmod", "chown", "lchown",
             "symlink", "symlink_to", "hardlink_to", "link_to", "truncate", "mkfifo", "mknod", "setuid", "chroot",
             "load_extension", "enable_load_extension", "executescript", "modules", "builtins", "subprocess",
             "socket", "importlib", "ctypes", "shutil", "sys", "open_code", "attrgetter", "methodcaller", "os", "io",
             "codecs", "posix", "pickle", "shlex", "runpy", "pty", "signal", "FileIO", "breakpoint", "executemany"}
CALL_ONLY = {"write_text", "write_bytes", "touch", "mkdir", "makedirs", "replace", "remove", "open", "connect",
             "read_text", "read_bytes", "execute"}
OS_ALLOWED = {"listdir", "scandir", "walk", "path", "stat", "lstat", "getcwd", "sep", "linesep", "fspath", "makedirs",
              "mkdir", "getpid", "cpu_count"}


def classify_python(code, in_kernel=True):
    """auto only when the code can be shown to read, compute and write literal files inside the write zones."""
    code = code or ""
    if SECRET_TEXT.search(code):
        return "deny", "程式提到憑證或密鑰"
    protected_write = PROTECTED_TEXT.search(code) and re.search(
        r"(open\([^)]*['\"][wax+]|\.write_|remove\(|unlink|rmtree|rmdir|rename|shutil|chmod|chown|subprocess|"
        r"os\.system|popen|\bINSERT\b|\bUPDATE\b|\bDELETE\b|\bDROP\b|\bALTER\b|truncate|symlink)", code, re.I)

    def refuse(why):
        return ("deny", f"程式提到保護路徑且含寫入或執行動作（{why}）") if protected_write else ("w2", why)

    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return refuse("Python 語法無法解析")
    modules, defined = {}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                if top not in SAFE_MODULES or (top == "os" and a.name not in ("os", "os.path")):
                    return refuse(f"匯入 {a.name}")
                modules[a.asname or top] = top
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if node.level or top not in SAFE_MODULES:
                return refuse(f"匯入 {node.module}")
            for a in node.names:
                if a.name == "*" or a.name in BAD_ATTRS or a.name.startswith("_") or (top == "sys" and a.name not in SYS_ALLOWED) \
                        or (top == "os" and node.module == "os" and a.name != "path"):
                    return refuse(f"匯入 {top}.{a.name}")
                if top == "hermes_tools" and not in_kernel:
                    return refuse("腳本不能使用 hermes_tools")
                defined.add(a.asname or a.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            defined.add(node.id)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
    if defined & (set(modules) | {"open"}):
        return refuse("重新定義模組名稱或 open")
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    for s in strings:
        if len(s) < 400 and "\n" not in s and ("/" in s or s.startswith((".", "~"))) and is_secret(real(s)):
            return "deny", "程式指向憑證或密鑰路徑"
    # a computed read path is only trusted when no literal in the code points above a secret store
    broad = any(s and len(s) < 400 and "\n" not in s and (s.startswith(("/", "~")) and holds_secrets(real(s))
                                                         or ".." in s.split("/")) for s in strings) \
        or any(isinstance(n, ast.Attribute) and n.attr in ("home", "cwd", "getcwd", "parent", "parents") for n in ast.walk(tree)) \
        or any(isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("expanduser", "expandvars") and n.args
               and not isinstance(n.args[0], ast.Constant) for n in ast.walk(tree))

    def literal(node):
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    def path_literal(node):
        """Path('literal') -> 'literal'"""
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Path" \
                and len(node.args) == 1 and not node.keywords:
            return literal(node.args[0])
        return None

    def check_write(target):
        if target is None or not _abs(target):
            return refuse("寫檔目標不是字面絕對路徑")
        tier, why = zone_write(real(target))
        return None if tier == "auto" else (tier, why)

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            up = parents.get(node)
            if node.id in modules:
                if not (isinstance(up, ast.Attribute) and up.value is node):
                    return refuse(f"模組 {node.id} 只能以屬性方式使用")
            elif node.id == "open":
                if not (isinstance(up, ast.Call) and up.func is node):
                    return refuse("把 open 當值傳遞")
            elif node.id not in defined and node.id not in SAFE_BUILTINS:
                return refuse(f"使用未知名稱 {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in BAD_ATTRS:
                return refuse(f"使用 .{node.attr}")
            base = node.value
            if node.attr in CALL_ONLY and not (isinstance(parents.get(node), ast.Call) and parents[node].func is node):
                return refuse(f"把 .{node.attr} 當值傳遞")
            if isinstance(base, ast.Name) and modules.get(base.id) == "sys" and node.attr not in SYS_ALLOWED:
                return refuse(f"使用 sys.{node.attr}")
            if isinstance(base, ast.Name) and modules.get(base.id) == "os" and node.attr not in OS_ALLOWED:
                return refuse(f"使用 os.{node.attr}")
            if isinstance(base, ast.Name) and base.id in modules and node.attr in ("os", "remove", "replace"):
                return refuse(f"使用 {base.id}.{node.attr}")
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open":
            target = literal(node.args[0]) if node.args else None
            mode_node = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            mode = "r" if mode_node is None else literal(mode_node)
            if mode is None or any(k.arg in (None, "opener", "file") for k in node.keywords):
                return refuse("open 的參數無法判斷")
            if set(mode) & set("wax+"):
                bad = check_write(target)
                if bad:
                    return bad
            elif target is None and broad:
                return refuse("在可能含密鑰的範圍內讀取動態路徑")
        elif isinstance(func, ast.Attribute):
            name, base = func.attr, func.value
            base_mod = modules.get(base.id) if isinstance(base, ast.Name) else None
            if name in ("write_text", "write_bytes", "touch"):
                bad = check_write(path_literal(base))
                if bad:
                    return bad
            elif name in ("mkdir", "makedirs"):
                target = literal(node.args[0]) if base_mod == "os" and node.args else path_literal(base)
                if target is None or not _abs(target) or not under(real(target), WRITE_ZONES):
                    return refuse("建立目錄的位置不在寫入區")
            elif name == "replace" and len(node.args) == 1:
                return refuse("replace 可能是搬移檔案")
            elif name == "remove" and base_mod:
                return refuse(f"使用 {base.id}.remove")
            elif name == "open":
                return refuse("使用 .open()")
            elif name == "execute" and "sqlite3" in modules.values():
                sql = literal(node.args[0]) if node.args else None
                if sql is None or ";" in sql.rstrip().rstrip(";") or not re.match(r"(?is)^\s*(select|with|explain|pragma\s+table_info)", sql):
                    return refuse("SQL 需是字面的單一查詢語句")
            elif name in ("read_text", "read_bytes") and path_literal(base) is None and broad:
                return refuse("在可能含密鑰的範圍內讀取動態路徑")
            elif name == "connect" and base_mod == "sqlite3":
                target = literal(node.args[0]) if node.args else None
                uri = any(k.arg == "uri" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords)
                if not (target and uri and target.startswith("file:") and "mode=ro" in target):
                    return refuse("sqlite3 需用 file:...?mode=ro 與 uri=True")
    return "auto", "Python 只讀取、計算或寫入工作區"


# ---------------------------------------------------------------- one command
def _sed_edit_ok(script):
    return bool(re.fullmatch(r"(\d+(,(\d+|\$))?\s*)?s([/|#,])(?:(?!\4)[^\n\\]|\\.)*\4(?:(?!\4)[^\n\\]|\\.)*\4[gIi0-9]*", script)
                or re.fullmatch(r"\d+(,(\d+|\$))?\s*d", script))


def classify_curl(args, ctx):
    flags = {"--silent", "--show-error", "--fail", "--head", "--location", "--compressed", "--verbose", "--include"}
    urls, results, i = [], [], 0
    while i < len(args):
        a = args[i]
        value = args[i + 1] if i + 1 < len(args) else ""
        if a in ("-m", "--max-time", "--connect-timeout", "--retry", "-A", "--user-agent"):
            i += 1
        elif a in ("-H", "--header"):
            if value.startswith("@"):
                return "w2", "curl 從檔案讀取標頭"
            i += 1
        elif a in ("-o", "--output"):
            if value != "/dev/null":
                if not _abs(value) and ctx.cwd is None:
                    return "w2", "curl 輸出到相對路徑"
                ctx.wrote = True
                results.append(zone_write(_resolve(value, ctx)))
            i += 1
        elif a.startswith("-") and not a.startswith("--") and len(a) > 1 and set(a[1:]) <= set("sSfLiIv"):
            pass
        elif a in flags:
            pass
        elif a.startswith("-"):
            return "w2", f"curl 參數 {a}（上傳、POST 或寫檔需核准）"
        else:
            urls.append(a)
        i += 1
    if not urls:
        return "w2", "curl 沒有網址"
    for u in urls:
        if "://" in u and not re.match(r"(?i)^https?://", u):
            return "w2", f"curl 非 http 網址 {u[:60]}"
        if re.match(r"(?i)^(https?://)?(127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])", u) and re.search(r"runtime/(status|state)|/readiness", u):
            return "w2", "這個 H3 端點的 GET 會改狀態"
    return _worst(results + [("auto", "網路讀取 GET")])


def classify_wget(args, ctx):
    output, prefix, urls, i = None, None, [], 0
    while i < len(args):
        a = args[i]
        if a in ("-O", "--output-document", "-qO"):
            output = args[i + 1] if i + 1 < len(args) else ""
            i += 1
        elif a.startswith("-qO") or a.startswith("--output-document="):
            output = a.split("=", 1)[1] if "=" in a else a[3:]
        elif a in ("-P", "--directory-prefix"):
            prefix = args[i + 1] if i + 1 < len(args) else ""
            i += 1
        elif a in ("-q", "--quiet", "-nv", "--no-verbose", "-c") or a.startswith(("--timeout=", "--tries=")):
            pass
        elif a.startswith("-"):
            return "w2", f"wget 參數 {a}"
        else:
            urls.append(a)
        i += 1
    if not urls or any("://" in u and not re.match(r"(?i)^https?://", u) for u in urls):
        return "w2", "wget 網址無法判斷"
    if output == "-":
        return "auto", "網路讀取到畫面"
    target = output if output is not None else prefix
    if target is None or (not _abs(target) and ctx.cwd is None):
        return "w2", "wget 沒有指定寫入區內的存檔位置"
    ctx.wrote = True
    path = _resolve(target, ctx)
    if output is not None:
        return zone_write(path)
    if under(path, PROTECTED) or is_secret(path):
        return "deny", f"下載到保護路徑 {path}"
    return ("auto", "下載到寫入區") if under(path, WRITE_ZONES) else ("w2", f"下載到允許區以外 {path}")


def classify_simple(words, ctx):
    """One simple command (no operators, redirects already removed, expansions already applied)."""
    cmd, args = words[0], words[1:]
    if "/" in cmd:
        full = real(cmd)
        base = os.path.basename(cmd)
        if full != os.path.realpath(f"/usr/bin/{base}") and full != os.path.realpath(f"{HOME}/.local/bin/{base}"):
            return "w2", f"以路徑執行程式 {cmd}"
        cmd = base
    if cmd in ("chattr", "setfattr", "setfacl", "mount", "umount"):
        return "deny", f"禁止修改檔案屬性或掛載（{cmd}）"
    if cmd in ("sudo", "pkexec", "doas", "nice", "nohup", "timeout", "env", "xargs", "stdbuf", "ionice", "setsid", "command"):
        rest = list(args)
        while rest and (rest[0].startswith("-") or re.fullmatch(r"\d+[smhd]?", rest[0]) or re.match(r"^\w+=", rest[0])):
            rest.pop(0)
        if cmd == "env" and not rest:
            return "deny", "列出環境變數（含密鑰）"
        if rest:
            inner = classify_simple(rest, Ctx(ctx.cwd, ctx.env))
            if inner[0] == "deny":
                return inner
        return "w2", f"{cmd} 包裝的指令"
    paths = _paths(args, ctx)
    if any(is_secret(p) for p in paths):
        return "deny", "指令碰到憑證或密鑰路徑"
    if cmd in ("printenv", "set", "export", "declare", "typeset"):
        return "deny", "列出或改動環境變數（含密鑰）"
    if cmd == "hermes":
        if args in (["--version"], ["--help"]):
            return "auto", "hermes 版本"
        if args[:1] == ["cron"] and len(args) > 1:
            if args[1] in ("list", "status", "runs", "history"):
                return "auto", "查詢排程"
            # a script / no-agent job would run code with no per-tool permission check
            if any(a.split("=")[0] in ("--script", "--no-agent", "--monitor-script", "--interpreter", "--accept-hooks") for a in args):
                return "deny", "排程不可直接執行腳本（會繞過權限檢查）"
            if args[1] in ("create", "add", "edit", "pause", "resume", "run", "remove", "rm", "delete", "cancel"):
                ctx.wrote = True
                return "w2", "建立或變更排程"
        return "deny", "透過終端機操作 Hermes 自身設定"
    if cmd == "hermes-safe-update":
        return "deny", "更新 Hermes 只能由使用者自己執行"
    short = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
    recursive = cmd in ("rg", "tar", "zip", "rsync") or any(a in ("--recursive", "--archive", "--dereference-recursive") for a in args) \
        or "r" in short or "R" in short or (cmd == "cp" and "a" in short)
    if cmd in ("grep", "egrep", "fgrep", "rg", "cp", "tar", "zip", "rsync", "diff") and recursive:
        if any(holds_secrets(p) for p in paths):
            return "deny", "遞迴讀取或複製會包含密鑰目錄"
        # the shell's cwd can be anywhere after an earlier `cd`: recursive reads need absolute paths
        positional = [a for a in args if not a.startswith("-")]
        if cmd in ("grep", "egrep", "fgrep", "rg"):
            positional = positional[1:]
        if ctx.cwd is None and (not positional or any(not _abs(a) for a in positional)):
            return "w2", "遞迴操作沒有使用絕對路徑"
        if ctx.cwd and holds_secrets(ctx.cwd) and (not positional or any(not _abs(a) for a in positional)):
            return "deny", "在含密鑰的目錄內遞迴"
    if cmd == "cd":
        if any(under(p, PROTECTED) and not under(p, ("/etc",)) for p in paths):
            return "deny", "不可切換到保護目錄（唯讀指令請用絕對路徑）"
        target = args[-1] if args else HOME
        ctx.cwd = real(target, ctx.cwd or BASE_CWD) if (_abs(target) or ctx.cwd) and target != "-" else None
        return "auto", "切換目錄"
    if cmd == "agent-job":
        if "--run" in args:
            return "deny", "agent-job --run 只供背景單元使用"
        if args[:1] in (["list"], ["--help"], ["-h"]) or args[:1] == ["status"]:
            return "auto", "查詢背景工作"
        if args[:1] == ["cancel"] and len(args) == 2 and re.fullmatch(r"[A-Za-z0-9_-]+", args[1]):
            ctx.wrote = True
            return "auto", "取消背景工作"
        if "--" not in args:
            return "deny", "用法: agent-job [--delay N] [--name X] -- <指令>"
        ctx.wrote = True
        return classify_job(args[args.index("--") + 1:])
    if cmd in MEDIA:
        if any(a in ("-h", "--help") for a in args) or (cmd == "motion3d" and args == ["--list"]):
            return "auto", "查看說明"
        tier, reason = classify_media(cmd, args)
        return (tier, reason) if tier == "deny" else ("job", f"{cmd} 必須用 agent-job 執行")
    if cmd == "ai-llm":
        if args in (["status"], ["help"]):
            return "auto", "查詢 ai-llm"
        if len(args) == 1 and args[0] in LLM_PROFILES:
            return "job", "切換模型必須用 agent-job --delay 3 執行"
        return "w2", "ai-llm 其他操作"
    positional = [a for a in args if not a.startswith("-")]
    writable = lambda targets: all(_abs(t) or ctx.cwd for t in targets)
    verdict = None
    if cmd in READ_ONLY:
        if cmd == "date" and any(a in ("-s", "--set") or a.startswith("--set=") for a in args):
            verdict = "設定系統時間"
        elif cmd == "file" and "-C" in args:
            verdict = "編譯 magic 檔"
        elif cmd in ("test", "[") and any("[" in a and "$" in a for a in args):
            verdict = "test 的陣列索引會執行指令"
        elif cmd == "jq" and any(re.search(r"\benv\b|\$ENV", a) for a in args):
            return "deny", "jq 讀取環境變數"
        elif cmd == "printf" and "-v" in args:
            verdict = "printf 寫入變數"
        elif cmd == "ps":
            takes_value = {"-o", "-O", "-C", "-u", "-U", "-g", "-G", "-p", "-t", "-q", "-s", "--format", "--sort"}
            if any(a.isalpha() and "e" in a and (i == 0 or args[i - 1] not in takes_value) for i, a in enumerate(args)):
                verdict = "ps 的 e 選項會列出環境變數"
    elif cmd == "find":
        acting = {"-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
        if any(a in acting for a in args):
            verdict = "find 帶執行或寫檔動作"
        elif "-delete" in args:
            roots = []
            for a in args:
                if a.startswith("-") or a in ("(", "!"):
                    break
                roots.append(a)
            if not roots or not writable(roots) or any(a in ("-L", "-follow", "-H") for a in args):
                verdict = "find -delete 的範圍無法判斷"
            else:
                ctx.wrote = True
                checks = [zone_remove(_resolve(r, ctx)) for r in roots]
                # deleting *inside* a free zone is fine even when the search starts at the zone itself
                checks = [("auto", "工作區內清理") if _resolve(r, ctx) in FREE_ZONES and ("-name" in args or "-mtime" in args or "-mmin" in args)
                          else c for r, c in zip(roots, checks)]
                return _worst(checks)
    elif cmd == "rg":
        if any(a.startswith("--pre") for a in args):
            verdict = "rg --pre 會執行程式"
    elif cmd == "awk":
        i, program = 0, None
        while i < len(args):
            if args[i] in ("-F", "-v"):
                i += 2
                continue
            if args[i].startswith("-F") or args[i].startswith("-v"):
                i += 1
                continue
            if args[i].startswith("-"):
                return "w2", f"awk 參數 {args[i]}"
            program = args[i]
            break
        if program is None:
            verdict = "awk 沒有程式"
        elif "ENVIRON" in program:
            return "deny", "awk 讀取環境變數"
        elif re.search(r"\bsystem\s*\(|\bgetline\b|(?<!\|)\|(?!\|)|\b(printf?)\b[^;}\n]*>|@", program):
            verdict = "awk 含執行、管線或寫檔"
    elif cmd == "sort" or cmd == "uniq":
        output = None
        if cmd == "sort":
            for i, a in enumerate(args):
                m = re.match(r"^-[bdfghiMnRrsuVzcCm]*o(.*)$", a)
                if m:
                    output = m.group(1) or (args[i + 1] if i + 1 < len(args) else "")
                elif a.startswith("--o"):
                    output = a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else "")
                elif a.startswith("--co"):
                    verdict = "sort 執行外部程式"
        elif len(positional) > 1:
            output = positional[1]
        if output is not None and verdict is None:
            if not writable([output]):
                return "w2", f"{cmd} 寫到相對路徑"
            ctx.wrote = True
            return zone_write(_resolve(output, ctx))
    elif cmd == "tree":
        if any(a.startswith("-o") for a in args):
            verdict = "tree 寫檔"
    elif cmd == "sed":
        in_place = any(a == "-i" or a.startswith("--in-place") or (a.startswith("-i") and len(a) > 1) for a in args)
        flags = [a for a in args if a.startswith("-")]
        script, targets = (positional[0], positional[1:]) if positional else ("", [])
        if not in_place and set(flags) <= {"-n"} and "-n" in flags and re.fullmatch(r"[0-9,$ ;p]+", script):
            pass
        elif not in_place and not set(flags) - {"-E", "-r"} and _sed_edit_ok(script):
            pass
        elif in_place and set(flags) <= {"-i", "-E", "-r"} and targets and writable(targets) and _sed_edit_ok(script):
            ctx.wrote = True
            return _worst([zone_write(_resolve(t, ctx)) for t in targets])
        else:
            verdict = "sed 指令無法確認安全"
    elif cmd == "nvidia-smi":
        if any(a.startswith("-") and not a.startswith(("--query", "--format", "-L", "-q", "-i", "--id")) for a in args):
            verdict = "nvidia-smi 非查詢參數"
    elif cmd == "amd-smi":
        if not args or args[0] not in ("list", "metric", "static", "monitor", "version"):
            verdict = "amd-smi 非查詢動作"
    elif cmd == "rocm-smi":
        if any(not (a.startswith("--show") or a in ("-d", "--json")) and a.startswith("-") for a in args):
            verdict = "rocm-smi 非查詢參數"
    elif cmd == "ss":
        if any(a == "--kill" or (a.startswith("-") and not a.startswith("--") and "K" in a) for a in args):
            verdict = "ss 中斷連線"
    elif cmd == "swapon":
        if args not in (["--show"], ["-s"]):
            verdict = "swapon 寫入動作"
    elif cmd == "journalctl":
        if any(a.startswith(("--vacuum", "--rotate", "--flush", "--sync", "--setup-keys", "--update-catalog", "--cursor-file", "--relinquish")) for a in args):
            verdict = "journalctl 維護動作"
    elif cmd == "systemctl":
        verbs = [a for a in args if not a.startswith("-")]
        safe = {"is-active", "is-enabled", "is-failed", "status", "show", "list-units", "list-unit-files", "list-timers", "cat"}
        if (verbs and verbs[0] not in safe) or any(a.startswith(("-H", "--host", "-M", "--machine")) for a in args):
            verdict = "systemctl 寫入動作"
    elif cmd == "git":
        rest, i = args, 0
        while i < len(rest) and rest[i] in ("-C", "--no-pager"):
            i += 2 if rest[i] == "-C" else 1
        sub = rest[i] if i < len(rest) else ""
        tail = rest[i + 1:]
        if sub not in ("status", "log", "diff", "show", "rev-parse", "ls-files") or \
                any(a.startswith(("--output", "--ext-diff", "--textconv", "--exec")) for a in tail):
            verdict = f"git {sub or '(未知)'} 不是唯讀子指令"
        else:
            # a repository's own config can run programs (fsmonitor, filters): never auto in a writable tree
            repos = [args[j + 1] for j, a in enumerate(args[:i]) if a == "-C" and j + 1 < len(args)] or ([ctx.cwd] if ctx.cwd else [])
            if not repos or not _abs(repos[-1]) or under(real(repos[-1]), WRITE_ZONES):
                return "w2", "git 唯讀指令需指向工作區以外的絕對路徑"
    elif cmd == "sqlite3":
        flags = [a for a in args if a.startswith("-")]
        ok_flags = {"-readonly", "-header", "-column", "-csv", "-json", "-line", "-markdown", "-noheader"}
        sql = positional[1] if len(positional) == 2 else ""
        if "-readonly" not in flags or set(flags) - ok_flags or len(positional) != 2 \
                or not re.match(r"(?is)^\s*(select|with|pragma\s+table_info|\.tables$|\.schema)", sql) \
                or re.search(r"(?i)\b(attach|insert|update|delete|drop|alter|create|replace|vacuum|load_extension|writefile|readfile|edit)\b", sql) \
                or "\n." in sql:
            verdict = "sqlite3 需用 -readonly 且只做查詢"
    elif cmd == "curl":
        tier, reason = classify_curl(args, ctx)
        if tier != "w2":
            return tier, reason
        verdict = reason
    elif cmd == "wget":
        tier, reason = classify_wget(args, ctx)
        if tier != "w2":
            return tier, reason
        verdict = reason
    elif cmd in ("python3", "python"):
        if len(args) >= 2 and args[0] == "-I" and args[1].endswith(".py") and _abs(args[1]) \
                and inside(real(args[1]), ("/mnt/c/ai_projects/agent_work",)) and os.path.isfile(real(args[1])) \
                and os.path.getsize(real(args[1])) < 200_000:
            ctx.python += 1
            tier, reason = classify_python(open(real(args[1]), errors="replace").read(), in_kernel=False)
            return tier, reason
        if len(args) >= 3 and args[0] == "-I" and args[1] == "-c":   # -I: nothing in the cwd can shadow a module
            return classify_python(args[2], in_kernel=False)
        if len(args) >= 2 and args[0] == "-c":
            tier, reason = classify_python(args[1], in_kernel=False)
            if tier == "auto":
                return "retry", "這段程式可以直接執行，但要寫成 python3 -I -c \"...\"（加上 -I）；請改好後重跑，不需要核准"
            if tier == "deny":
                return tier, reason
        verdict = "python 只有 `python3 -I -c` 或 `python3 -I <agent_work 內的腳本>` 且通過檢查才自動執行"
    elif cmd in ("rm", "rmdir", "unlink"):
        flags = [a for a in args if a.startswith("-") and a != "--"]
        if any(not re.fullmatch(r"-[rRfvd]+|--recursive|--force|--verbose|--dir", f) for f in flags) or not positional \
                or not writable(positional):
            verdict = f"{cmd} 的目標無法判斷（請用絕對路徑）"
        else:
            ctx.wrote = True
            checks = []
            for t in positional:
                base = ctx.cwd or BASE_CWD
                p = real(t, base) if t.endswith("/") else link_path(t, base)
                if os.path.dirname(p) in FREE_ZONES and os.path.basename(p).startswith(("*", ".*", "?")):
                    checks.append(("w2", f"一次清掉整個工作區 {p}"))
                    continue
                matches = glob.glob(p)[:5000] if any(c in t for c in "*?[") else []
                checks += [zone_remove(link_path(m)) for m in matches] or [zone_remove(p)]
            return _worst(checks)
    elif cmd == "mv":
        flags = [a for a in args if a.startswith("-") and a != "--"]
        if set(flags) - {"-f", "-n", "-v", "-i"} or len(positional) < 2 or not writable(positional):
            verdict = "mv 的來源或目標無法判斷（請用絕對路徑）"
        else:
            ctx.wrote = True
            base = ctx.cwd or BASE_CWD
            dest, checks = _resolve(positional[-1], ctx), []
            for src in positional[:-1]:
                sources = [link_path(m) for m in glob.glob(link_path(src, base))] if any(c in src for c in "*?[") else []
                for s in sources or [real(src, base) if src.endswith("/") else link_path(src, base)]:
                    checks.append(zone_remove(s))
                    final = os.path.join(dest, os.path.basename(s)) if os.path.isdir(dest) else dest
                    checks.append(zone_write(os.path.realpath(final)))
            return _worst(checks)
    elif cmd in ("mkdir", "touch", "cp", "tee", "truncate"):
        flags = [a for a in args if a.startswith("-")]
        targets = list(positional)
        if cmd == "truncate":
            targets = [a for i, a in enumerate(args) if not a.startswith("-") and (i == 0 or args[i - 1] not in ("-s", "--size"))]
        if not targets:
            return ("auto", "tee 到畫面") if cmd == "tee" else ("w2", f"{cmd} 沒有目標")
        if not writable(targets[-1:] if cmd == "cp" else targets):
            return _worst([("w2", "寫入目標是相對路徑")] + [("deny", "寫入保護路徑") for p in paths if under(p, PROTECTED)])
        ctx.wrote = True
        if cmd == "mkdir":
            checks = [zone_write(_resolve(t, ctx)) for t in targets if not os.path.isdir(_resolve(t, ctx))]
            checks += [("deny", f"保護路徑 {t}") for t in targets if under(_resolve(t, ctx), PROTECTED)]
            return _worst(checks)
        if cmd == "cp":
            if set(flags) - {"-r", "-R", "-a", "-p", "-v", "-n", "-f"} or len(targets) < 2:
                return _worst([("w2", "cp 參數需要確認")] + [("deny", "寫入保護路徑") for p in paths[-1:] if under(p, PROTECTED)])
            dest, checks = _resolve(targets[-1], ctx), []
            for src in targets[:-1]:
                final = os.path.join(dest, os.path.basename(src.rstrip("/"))) if os.path.isdir(dest) else dest
                checks.append(zone_write(os.path.realpath(final)))
            return _worst(checks)
        return _worst([zone_write(_resolve(t, ctx)) for t in targets])
    else:
        verdict = f"不在自動清單的指令: {cmd}"
    if verdict is None:
        return "auto", f"唯讀指令 {cmd}"
    if any(under(p, PROTECTED) and not under(p, ("/etc",)) for p in paths):
        return "deny", f"{verdict}，且碰到保護路徑"
    return "w2", verdict


# ---------------------------------------------------------------- shell
class Unparsable(Exception):
    pass


def _find_paren(s, i):
    """Index of the ')' closing the '$(' whose body starts at *i*."""
    depth, quote = 1, None
    while i < len(s):
        c = s[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    raise Unparsable("括號不成對")


def tokenize(s):
    """-> list of ('op', text) and ('word', [(kind, value, quoted), ...])"""
    tokens, parts, i, n = [], None, 0, len(s)

    def add(kind, value, quoted):
        nonlocal parts
        if parts is None:
            parts = []
        if kind == "lit" and parts and parts[-1][0] == "lit" and parts[-1][2] == quoted:
            parts[-1] = ("lit", parts[-1][1] + value, quoted)
        else:
            parts.append((kind, value, quoted))

    def flush():
        nonlocal parts
        if parts is not None:
            tokens.append(("word", parts))
            parts = None

    def dollar(i, quoted):
        nxt = s[i + 1:i + 2]
        if nxt == "(":
            if s[i + 2:i + 3] == "(":
                raise Unparsable("算術展開")
            end = _find_paren(s, i + 2)
            add("sub", s[i + 2:end], quoted)
            return end + 1
        if nxt == "{":
            m = re.match(r"\$\{([A-Za-z_]\w*)\}", s[i:])
            if not m:
                raise Unparsable("複雜的變數展開")
            add("var", m.group(1), quoted)
            return i + m.end()
        m = re.match(r"\$([A-Za-z_]\w*)", s[i:])
        if m:
            add("var", m.group(1), quoted)
            return i + m.end()
        if nxt == "?":
            add("lit", "0", quoted)
            return i + 2
        if nxt and nxt in "@*#!$-0123456789":
            add("var", nxt, quoted)
            return i + 2
        if nxt and nxt in "'\"" and not quoted:
            raise Unparsable("$'...' 引號")
        add("lit", "$", quoted)
        return i + 1

    while i < n:
        c = s[i]
        if c in " \t":
            flush()
            i += 1
        elif c == "\r":
            raise Unparsable("控制字元")
        elif c == "\n":
            flush()
            tokens.append(("op", ";"))
            i += 1
        elif c == "#" and parts is None:
            while i < n and s[i] != "\n":
                i += 1
        elif c == "\\":
            if s[i + 1:i + 2] != "\n":
                add("lit", s[i + 1:i + 2], True)
            i += 2
        elif c == "'":
            end = s.find("'", i + 1)
            if end < 0:
                raise Unparsable("引號不成對")
            add("lit", s[i + 1:end], True)
            i = end + 1
        elif c == '"':
            i += 1
            add("lit", "", True)
            while i < n and s[i] != '"':
                if s[i] == "\\" and s[i + 1:i + 2] in ('"', "\\", "$", "`", "\n"):
                    if s[i + 1] != "\n":
                        add("lit", s[i + 1], True)
                    i += 2
                elif s[i] == "$":
                    i = dollar(i, True)
                elif s[i] == "`":
                    raise Unparsable("反引號")
                else:
                    add("lit", s[i], True)
                    i += 1
            if i >= n:
                raise Unparsable("引號不成對")
            i += 1
        elif c == "$":
            i = dollar(i, False)
        elif c == "`":
            raise Unparsable("反引號")
        elif c in ";&|<>()":
            m = re.match(r"&&|\|\||>>|&>|>&|<<|<\(|>\(|\|&|;;|[;&|<>()]", s[i:])
            op = m.group(0)
            if op in ("<<", "<(", ">(", "|&", ";;"):
                raise Unparsable("heredoc、行程替換或複雜運算子")
            if op[0] in "<>" and parts is not None and len(parts) == 1 and parts[0] == ("lit", "2", False):
                parts = None
            elif op[0] in "<>" and parts is not None and len(parts) == 1 and parts[0] == ("lit", "1", False):
                parts = None
            flush()
            tokens.append(("op", op))
            i += len(op)
        else:
            if c == "{" and re.match(r"\{[^}\s]*(,|\.\.)[^}\s]*\}", s[i:]):
                raise Unparsable("大括號展開")
            add("lit", c, False)
            i += 1
    flush()
    return tokens


def _literal_word(tok):
    return tok[0] == "word" and all(k == "lit" and not q for k, _, q in tok[1]) and "".join(v for _, v, _ in tok[1]) or None


def _expand(parts, ctx, results, depth):
    """-> (list of words, opaque)"""
    words, current, opaque, has = [], "", False, False
    for kind, value, quoted in parts:
        if kind == "lit":
            current += value
            has = True
            continue
        if kind == "var":
            got = ctx.env.get(value)
            if value not in ctx.env and value not in PLAIN_VARS:
                secret = re.search(r"(?i)key|token|secret|passw|cred|auth", value)
                results.append(("deny" if secret else "w2", f"讀取本指令未設定的變數 ${value}"))
        else:
            sub = Ctx(ctx.cwd, ctx.env, read_only=True)
            results.append(_run_shell(value, sub, depth + 1))
            ctx.python += sub.python
            got = None
        if got is None:
            opaque, has = True, True
            current += "\0"
        elif quoted:
            current += got
            has = True
        else:
            pieces = got.split()
            if pieces:
                current += pieces[0]
                for p in pieces[1:]:
                    words.append(current)
                    current = p
                has = True
    if has:
        words.append(current)
    return words, opaque


def _run_command(tokens, ctx, results, depth):
    """One command between control operators (words and redirections)."""
    words, opaque, i = [], False, 0
    redirects = []
    assigns = []
    while i < len(tokens):
        kind, value = tokens[i]
        if kind == "op":
            if value not in ("<", ">", ">>", "&>", ">&"):
                results.append(("w2", f"複雜的 shell 語法 {value}"))
                return
            if i + 1 >= len(tokens) or tokens[i + 1][0] != "word":
                results.append(("w2", "重導向沒有目標"))
                return
            expanded, op_opaque = _expand(tokens[i + 1][1], ctx, results, depth)
            redirects.append((value, expanded, op_opaque))
            i += 2
            continue
        first = value[0] if value else None
        match = first and first[0] == "lit" and not first[2] and re.match(r"^([A-Za-z_]\w*)=", first[1])
        if match and not words:
            rest = [("lit", first[1][match.end():], False)] + value[1:]
            expanded, o = _expand(rest, ctx, results, depth)
            assigns.append((match.group(1), None if o else " ".join(expanded)))
        else:
            expanded, o = _expand(value, ctx, results, depth)
            if not words and o:
                results.append(("w2", "指令名稱是動態的"))
                return
            words += expanded
            opaque |= o
        i += 1
    if assigns:
        if words:
            results.append(("w2", "指定環境變數再執行"))
            return
        for name, val in assigns:
            if RISKY_ENV.match(name):
                results.append(("w2", f"改動環境變數 {name}"))
            ctx.env[name] = val
    wrote_before = ctx.wrote
    for op, target, op_opaque in redirects:
        name = target[0] if len(target) == 1 else None
        if op == ">&" and name in ("1", "2"):
            continue
        if name == "/dev/null":
            continue
        if op_opaque or name is None:
            results.append(("w2", "重導向目標是動態的"))
            continue
        if op == "<":
            if is_secret(_resolve(name, ctx)):
                results.append(("deny", "讀取密鑰檔"))
            continue
        if not _abs(name) and ctx.cwd is None:
            results.append(("deny", "重導向到保護路徑") if under(_resolve(name, ctx), PROTECTED) else ("w2", "重導向到相對路徑"))
            continue
        ctx.wrote = True
        results.append(zone_write(_resolve(name, ctx)))
    if not words:
        return
    if words[0] in KEYWORDS:
        results.append(("w2", f"shell 控制語法 {words[0]}"))
        return
    base = os.path.basename(words[0])
    unsafe_printf = base == "printf" and (len(words) < 2 or "\0" in words[1] or words[1].startswith("-"))
    if opaque and (base not in OPAQUE_OK or unsafe_printf):
        literal = classify_simple([w for w in words if "\0" not in w], Ctx(ctx.cwd, ctx.env))
        results.append(literal if literal[0] == "deny" else ("w2", f"{base} 的參數要執行後才知道"))
        return
    results.append(classify_simple([w.replace("\0", "_opaque_") for w in words], ctx))
    if ctx.read_only and ctx.wrote and not wrote_before:
        results.append(("w2", "指令替換內含寫入動作"))


def _run_tokens(tokens, ctx, results, depth, budget):
    command, i = [], 0

    def flush():
        if command:
            _run_command(list(command), ctx, results, depth)
            command.clear()

    while i < len(tokens):
        kind, value = tokens[i]
        if kind == "op" and value in (";", "&&", "||", "|"):
            flush()
            i += 1
            continue
        if not command and kind == "word" and _literal_word(tokens[i]) == "for":
            # for NAME in WORDS ; do BODY ; done  -> BODY is classified once per literal value
            name = _literal_word(tokens[i + 1]) if i + 1 < len(tokens) else None
            if not name or not re.fullmatch(r"[A-Za-z_]\w*", name) or RISKY_ENV.match(name) \
                    or i + 2 >= len(tokens) or _literal_word(tokens[i + 2]) != "in":
                raise Unparsable("無法解析的 for 迴圈")
            j, values = i + 3, []
            while j < len(tokens) and tokens[j][0] == "word":
                expanded, o = _expand(tokens[j][1], ctx, results, depth)
                globbing = any(k == "lit" and not q and any(c in v for c in "*?[") for k, v, q in tokens[j][1])
                if globbing and not o:   # expand now, as bash will at loop start
                    found = []
                    for w in expanded:
                        if os.path.isabs(w) or ctx.cwd:
                            found += sorted(glob.glob(w, root_dir=None if os.path.isabs(w) else ctx.cwd))
                    expanded, o = found, not found or len(found) > 100
                values += [None] if o else expanded
                j += 1
            while j < len(tokens) and tokens[j] == ("op", ";"):
                j += 1
            if j >= len(tokens) or _literal_word(tokens[j]) != "do":
                raise Unparsable("for 沒有 do")
            start, level, k, at_start = j + 1, 1, j + 1, True
            while k < len(tokens):
                word = _literal_word(tokens[k]) if tokens[k][0] == "word" else None
                if at_start and word == "for":
                    level += 1
                elif at_start and word == "done":
                    level -= 1
                    if not level:
                        break
                at_start = tokens[k][0] == "op" or word == "do"
                k += 1
            if k >= len(tokens):
                raise Unparsable("for 沒有 done")
            budget[0] -= max(len(values), 1)
            if budget[0] < 0 or depth > 3:
                raise Unparsable("迴圈太大")
            for v in values or [None]:
                ctx.env[name] = v
                _run_tokens(tokens[start:k], ctx, results, depth + 1, budget)
            ctx.env[name] = None
            i = k + 1
            continue
        command.append(tokens[i])
        i += 1
    flush()


def _run_shell(command, ctx, depth=0):
    if depth > 4:
        raise Unparsable("巢狀太深")
    results = []
    _run_tokens(tokenize(command), ctx, results, depth, [200])
    return _worst(results)


def classify_command(command, workdir=None):
    if not isinstance(command, str) or not command.strip():
        return "w2", "空白或無法讀取的指令"
    if SECRET_TEXT.search(command):
        return "deny", "指令提到憑證或密鑰"
    if FORBIDDEN_TEXT.search(command):
        return "deny", "禁止修改檔案屬性或掛載"
    ctx = Ctx(cwd=real(workdir) if workdir else None)
    try:
        if len(command) > 20_000:
            raise Unparsable("指令太長")
        tier, reason = _run_shell(command, ctx)
    except (Unparsable, RecursionError, IndexError) as exc:
        if PROTECTED_TEXT.search(command.replace("/etc/", " ")) or ETC_WRITE.search(command):
            return "deny", f"無法解析（{exc}）且提到保護路徑"
        return "w2", f"無法解析：{exc}"
    # a script is checked as it is now: nothing in the same line may rewrite it first
    if tier == "auto" and ctx.python and (ctx.wrote or ctx.python > 1):
        return "w2", "執行腳本的同一行還有寫入或另一支腳本"
    if workdir:
        wd = real(workdir)
        if is_secret(wd) or (under(wd, PROTECTED) and tier != "auto"):
            return "deny", f"在保護目錄 {wd} 內執行非唯讀指令"
    if tier != "auto" and ETC_WRITE.search(command):
        return "deny", "修改 /etc"
    if tier == "w2" and PROTECTED_TEXT.search(command.replace("/etc/", " ")) \
            and re.search(r"\b(rm|mv|chmod|chown|truncate|dd|shred|ln|install|rsync|rename)\b", command):
        return "deny", f"修改保護路徑（{reason}）"
    return tier, reason


def classify_code(code):
    return classify_python(code, in_kernel=True)


def _patch_targets(args):
    paths = [args.get("path")] if args.get("path") else []
    for line in str(args.get("patch") or "").splitlines():
        m = re.match(r"\*\*\* (?:Add|Update|Delete) File:\s*(.+)$", line) or re.match(r"\*\*\* Move to:\s*(.+)$", line)
        if m:
            paths += [p.strip() for p in m.group(1).split("->")]
    return paths


def classify_tool(tool, args):
    """Entry point for every tool call of a gated session."""
    args = args if isinstance(args, dict) else {}
    if tool == "terminal":
        return classify_command(args.get("command"), args.get("workdir") or args.get("cwd"))
    if tool == "execute_code":
        return classify_code(args.get("code"))
    if tool in ("write_file", "patch"):
        targets = _patch_targets(args)
        if not targets:
            return "w2", "看不出寫入目標"
        results = []
        deletes = "*** Delete File:" in str(args.get("patch") or "") or "*** Move to:" in str(args.get("patch") or "")
        for t in targets:
            path = real(str(t))
            tier, reason = zone_write(path)
            if deletes and tier == "auto":
                tier, reason = zone_remove(path)
            elif tool == "patch" and tier == "auto" and not inside(path, FREE_ZONES):
                tier, reason = "w2", f"patch 修改檔案 {t}"
            if not _abs(str(t)) and tier == "auto":
                tier, reason = "w2", f"相對路徑 {t}"
            results.append((tier, reason))
        return _worst(results)
    if tool in ("read_file", "search_files"):
        path = real(str(args.get("path") or "."))
        if is_secret(path) or SECRET_TEXT.search(str(args.get("path") or "") + " " + str(args.get("file_glob") or "")):
            return "deny", "讀取憑證或密鑰"
        if tool == "search_files" and holds_secrets(path):
            return "deny", "搜尋範圍包含密鑰目錄，請指定較小的目錄"
        return "auto", "唯讀"
    if tool == "process_manage":
        action = str(args.get("action") or "")
        if action in ("list", "poll", "log", "wait", "kill"):
            return "auto", f"管理本 agent 啟動的程序: {action}"
        return "w2", f"對背景程序輸入或操作: {action}"
    return "auto", "不涉及系統寫入"


# ---------------------------------------------------------------- the line shown on the approval button
PLAIN = (
    (r"\b(sudo|pkexec|doas)\b", "用系統管理員權限執行，可能改動整個系統，不一定能復原"),
    (r"\b(rm|rmdir|unlink|shred)\b|-delete\b", "刪除檔案，刪掉後無法復原（除非另有備份）"),
    (r"\b(apt|apt-get|dpkg|pip3?|npm|pnpm|uv|snap|flatpak)\b", "安裝或移除套件，可以移除但不保證完全回到原狀"),
    (r"\bsystemctl\b.*\b(stop|restart|disable|kill|mask)\b", "停止或重啟服務，進行中的工作會中斷；服務可以再啟動"),
    (r"\bsystemctl\b", "改變服務設定或狀態，多數可以改回來"),
    (r"\b(kill|pkill|killall)\b", "結束程序，未儲存的工作會遺失"),
    (r"\bgit\b.*\b(push|reset|clean|checkout|rebase)\b", "改動 Git 歷史、工作目錄或遠端，部分無法復原"),
    (r"\b(chmod|chown)\b", "改變檔案權限或擁有者，可以改回來但要知道原值"),
    (r"\b(curl|wget|scp|rsync|ssh)\b", "把資料送到網路或連到其他主機，送出後收不回"),
    (r"\bhermes\s+cron\b", "建立或變更分身的排程，之後會自動執行；可以用移除指令撤銷"),
    (r"\bcrontab\b|\bsystemd-run\b", "建立排程或背景工作，之後會自動執行；可以刪除"),
    (r"\bmv\b", "搬移或改名既有檔案；可以搬回，但被蓋掉的內容無法復原"),
    (r"\b(cp|tee|dd|truncate)\b|>", "寫入或覆蓋檔案，原內容可能無法復原"),
)


def describe(tool, args):
    """One plain sentence: what the action does and whether it can be undone."""
    args = args if isinstance(args, dict) else {}
    if tool in ("write_file", "patch"):
        return "改寫檔案內容，原內容無法復原（除非另有備份）"
    if tool == "execute_code":
        return "執行一段 Python 程式，影響取決於內容，可能無法復原"
    if tool == "process_manage":
        return "對背景程序送出輸入，效果取決於該程序"
    command = str(args.get("command") or "")
    for pattern, text in PLAIN:
        if re.search(pattern, command):
            return text
    return "執行系統無法自動判斷安全性的指令，請看清楚內容再決定"
