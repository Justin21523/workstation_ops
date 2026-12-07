"""M13-4 three-tier permission policy, shared by the discord-guard plugin and agent-job.

classify_*() returns (tier, reason):
  "auto"  run without asking (read-only, new files inside the write zones, the media/LLM tools)
  "w2"    needs the Owner's button
  "deny"  never runs, no button
  "job"   must be run through agent-job (told to the model, no button)
The auto tier is an allow-list: whatever is not positively recognised is "w2".
"""
import glob
import os
import re
import shlex

HOME = os.path.expanduser("~")
# Relative paths in commands are read against the configured terminal cwd. The real cwd can drift with
# `cd`, so relative *write* targets are never auto-approved.
BASE_CWD = f"{HOME}/.hermes/workspaces/sandbox"
WRITE_ZONES = ("/mnt/c/ai_projects/agent_work", "/mnt/c/ai_projects/ltx_previews", "/mnt/c/ai_projects/assets3d",
               "/mnt/c/ai_projects/motions", "/tmp")
# Never writable. Reading stays allowed (analysis of H3, listing models).
PROTECTED = (
    "/mnt/c/ai_models", "/mnt/c/ai_tools/RVC", "/mnt/c/ai_projects/minimax-h3-comfyui", "/mnt/backup6tb",
    "/var/lib/h3-studio", "/var/log/h3-studio",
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
                            r"\.hermes/(plugins|config\.yaml)|hermes-gateway)", re.I)
CODE_WRITE = re.compile(r"(open\([^)]*['\"][wax+]|\.write|remove\(|unlink|rmtree|rmdir|rename|replace\(|shutil|"
                        r"chmod|chown|subprocess|os\.system|popen|\bINSERT\b|\bUPDATE\b|\bDELETE\b|\bDROP\b|"
                        r"\bALTER\b|truncate|mkdir|symlink|\.dump\(|to_csv|save\()", re.I)

READ_ONLY = {"ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "wc", "stat", "du", "df", "free", "uptime", "ps",
             "pgrep", "date", "echo", "printf", "pwd", "which", "type", "file", "sha256sum", "md5sum", "cut", "tr",
             "jq", "realpath", "readlink", "dirname", "basename", "id", "whoami", "true", "false", "test", "[",
             "lsblk", "lscpu", "uname", "nproc", "sleep", "column", "comm", "diff", "cmp", "zcat"}
OPERATORS = {";", "&&", "||", "|"}
REDIRECTS = {">", ">>", "<", "&>", ">&", "2>"}
MEDIA = ("ltx-preview", "asset3d", "motion3d")
LLM_PROFILES = {"q6", "fast", "iq3s", "iq3s-max", "fast-mx", "cydonia"}
JOB_COMMANDS = MEDIA + ("ai-llm",)


def real(path, base=BASE_CWD):
    path = path.replace("${HOME}", HOME).replace("$HOME", HOME)
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(base, path)
    return os.path.realpath(path)


def under(path, roots):
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def is_secret(path):
    if under(path, SECRET_DIRS) or SECRET_NAME.match(os.path.basename(path)):
        return True
    return any(under(path, tuple(glob.glob(g))) for g in SECRET_GLOBS)


def holds_secrets(path):
    """True when walking *path* recursively would reach a secret store."""
    roots = list(SECRET_DIRS) + [f"{HOME}/.hermes/.env"]
    return any(r == path or r.startswith(path.rstrip("/") + "/") for r in roots)


def zone_write(path):
    """A write target: auto only for a file that does not exist yet, inside a write zone."""
    if is_secret(path):
        return "deny", f"寫入憑證或密鑰路徑 {path}"
    if under(path, PROTECTED):
        return "deny", f"寫入保護路徑 {path}"
    if not under(path, WRITE_ZONES):
        return "w2", f"寫入允許區以外的路徑 {path}"
    if os.path.lexists(path):
        return "w2", f"覆寫或修改既有檔案 {path}"
    return "auto", f"在允許區新增 {path}"


def _worst(results):
    order = {"deny": 3, "job": 2, "w2": 1, "auto": 0}
    return max(results, key=lambda r: order[r[0]]) if results else ("auto", "唯讀")


def _paths(args):
    """Arguments that look like paths (options of the form --x=path included), globs expanded."""
    out = []
    for a in args:
        if a.startswith("-"):
            if "=" not in a:
                continue
            a = a.split("=", 1)[1]
        if not a:
            continue
        p = real(a)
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
        if not os.path.isabs(os.path.expanduser(value)):
            results.append(("w2", f"{opt} 不是絕對路徑"))
        elif under(real(value), PROTECTED) or is_secret(real(value)):
            results.append(("deny", f"{opt} 指向保護路徑 {value}"))
        elif not under(real(value), WRITE_ZONES):
            results.append(("w2", f"{opt} 在允許區以外: {value}"))
    for a in args:
        if is_secret(real(a)):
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
    """The command handed to agent-job. Only the four allowed programs, no paths, no shell."""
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
    # agent-job has no button of its own: anything that is not plainly allowed is refused.
    return (tier, reason) if tier == "auto" else ("deny", f"agent-job 不接受：{reason}")


def classify_simple(words):
    """One simple command (no operators, redirects already removed)."""
    cmd, args = words[0], words[1:]
    if "=" in cmd:
        return "w2", "指定環境變數再執行"
    if "/" in cmd:
        full = real(cmd)
        base = os.path.basename(cmd)
        if full != os.path.realpath(f"/usr/bin/{base}") and full != os.path.realpath(f"{HOME}/.local/bin/{base}"):
            return "w2", f"以路徑執行程式 {cmd}"
        cmd = base
    paths = _paths(args)
    if any(is_secret(p) for p in paths):
        return "deny", "指令碰到憑證或密鑰路徑"
    if cmd in ("env", "printenv", "set", "export", "declare"):
        return "deny", "列出或改動環境變數（含密鑰）"
    if cmd == "hermes":
        if args in (["--version"], ["--help"]):
            return "auto", "hermes 版本"
        return "deny", "透過終端機操作 Hermes 自身設定"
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
        if not positional or any(not os.path.isabs(os.path.expanduser(a.replace("$HOME", HOME))) for a in positional):
            return "w2", "遞迴操作沒有使用絕對路徑"
    if cmd == "cd":
        if any(under(p, PROTECTED) for p in paths):
            return "deny", "不可切換到保護目錄（唯讀指令請用絕對路徑）"
        return "auto", "切換目錄"
    if cmd == "agent-job":
        if "--run" in args:
            return "deny", "agent-job --run 只供背景單元使用"
        if args[:1] in (["list"], ["--help"], ["-h"]) or args[:1] == ["status"]:
            return "auto", "查詢背景工作"
        if "--" not in args:
            return "deny", "用法: agent-job [--delay N] [--name X] -- <指令>"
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
    verdict = None
    if cmd in READ_ONLY:
        if cmd == "date" and any(a in ("-s", "--set") or a.startswith("--set=") for a in args):
            verdict = "設定系統時間"
        elif cmd == "file" and "-C" in args:
            verdict = "編譯 magic 檔"
        elif cmd == "ps":
            takes_value = {"-o", "-O", "-C", "-u", "-U", "-g", "-G", "-p", "-t", "-q", "-s", "--format", "--sort"}
            if any(a.isalpha() and "e" in a and (i == 0 or args[i - 1] not in takes_value) for i, a in enumerate(args)):
                verdict = "ps 的 e 選項會列出環境變數"
    elif cmd == "find":
        if any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls") for a in args):
            verdict = "find 帶刪除、執行或寫檔動作"
    elif cmd == "rg":
        if any(a.startswith("--pre") for a in args):
            verdict = "rg --pre 會執行程式"
    elif cmd in ("sort", "uniq", "tree"):
        positional = [a for a in args if not a.startswith("-")]
        if any(a == "-o" or a.startswith(("--output", "--compress-program")) or (a.startswith("-o") and len(a) > 2) for a in args) \
                or (cmd == "uniq" and len(positional) > 1):
            verdict = f"{cmd} 寫入輸出檔"
    elif cmd == "sed":
        scripts = [a for a in args if not a.startswith("-")][:1]
        if "-n" not in args or any(a.startswith("-") and a != "-n" for a in args) or not scripts \
                or not re.fullmatch(r"[0-9,$ ;p]+", scripts[0]):
            verdict = "sed 不是單純的列印行數"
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
            repos = [args[j + 1] for j, a in enumerate(args[:i]) if a == "-C" and j + 1 < len(args)]
            if not repos or not os.path.isabs(os.path.expanduser(repos[-1])) or under(real(repos[-1]), WRITE_ZONES):
                verdict = "git 唯讀指令需用 -C 指向允許區以外的絕對路徑"
                return "w2", verdict
    elif cmd == "sqlite3":
        positional = [a for a in args if not a.startswith("-")]
        flags = [a for a in args if a.startswith("-")]
        ok_flags = {"-readonly", "-header", "-column", "-csv", "-json", "-line", "-markdown", "-noheader"}
        sql = positional[1] if len(positional) == 2 else ""
        if "-readonly" not in flags or set(flags) - ok_flags or len(positional) != 2 \
                or not re.match(r"(?is)^\s*(select|with|pragma\s+table_info|\.tables$|\.schema)", sql) \
                or re.search(r"(?i)\b(attach|insert|update|delete|drop|alter|create|replace|vacuum|load_extension|writefile|readfile|edit)\b", sql) \
                or "\n." in sql:
            verdict = "sqlite3 需用 -readonly 且只做查詢"
    elif cmd == "curl":
        allowed = {"-s", "-S", "-sS", "-i", "-I", "-f", "-sf", "-fsS", "-v", "--silent", "--show-error", "--fail", "--head"}
        urls, skip = [], False
        for a in args:
            if skip:
                skip = False
            elif a in ("-m", "--max-time", "--connect-timeout"):
                skip = True
            elif a.startswith("-"):
                if a not in allowed:
                    verdict = f"curl 參數 {a}"
            else:
                urls.append(a)
        if not urls or not all(re.match(r"^(https?://)?(127\.0\.0\.1|localhost)(:\d+)?(/[^@]*)?$", u) for u in urls):
            verdict = verdict or "對本機以外的網路存取或上傳"
        elif any(re.search(r"runtime/(status|state)|/readiness", u) for u in urls):
            verdict = "這個 H3 端點的 GET 會改狀態"
    elif cmd in ("mkdir", "touch", "cp", "tee"):
        targets = [a for a in args if not a.startswith("-")]
        flags = [a for a in args if a.startswith("-")]
        if not targets:
            return ("auto", "tee 到畫面") if cmd == "tee" else ("w2", f"{cmd} 沒有目標")
        if any(not os.path.isabs(os.path.expanduser(t.replace("$HOME", HOME))) for t in (targets[-1:] if cmd == "cp" else targets)):
            return _worst([("w2", "寫入目標是相對路徑")] + [("deny", "寫入保護路徑") for p in paths if under(p, PROTECTED)])
        if cmd == "mkdir":
            checks = [zone_write(real(t)) for t in targets if not os.path.isdir(real(t))]
            checks += [("deny", f"保護路徑 {t}") for t in targets if under(real(t), PROTECTED)]
            return _worst(checks)
        if cmd == "cp":
            if set(flags) - {"-r", "-R", "-a", "-p", "-v", "-n"} or len(targets) < 2:
                return _worst([("w2", "cp 參數需要確認")] + [("deny", "寫入保護路徑") for p in paths[-1:] if under(p, PROTECTED)])
            dest, checks = real(targets[-1]), []
            for src in targets[:-1]:
                final = os.path.join(dest, os.path.basename(src.rstrip("/"))) if os.path.isdir(dest) else dest
                checks.append(zone_write(final))
            return _worst(checks)
        return _worst([zone_write(real(t)) for t in targets])
    else:
        verdict = f"不在自動清單的指令: {cmd}"
    if verdict is None:
        return "auto", f"唯讀指令 {cmd}"
    if any(under(p, PROTECTED) for p in paths):
        return "deny", f"{verdict}，且碰到保護路徑"
    return "w2", verdict


def classify_command(command, workdir=None):
    if not isinstance(command, str) or not command.strip():
        return "w2", "空白或無法讀取的指令"
    if SECRET_TEXT.search(command):
        return "deny", "指令提到憑證或密鑰"
    complex_why = None
    if "\n" in command.strip() or "\r" in command:
        complex_why = "多行指令"
    elif re.search(r"`|\$\(|<\(|>\(|<<|\$[A-Za-z_{(@*0-9#?!$-]", command.replace("$HOME", "").replace("${HOME}", "")):
        complex_why = "含變數、指令替換或 heredoc"
    elif re.search(r"\{[^}]*(,|\.\.)[^}]*\}", command):
        complex_why = "含大括號展開"
    words = []
    if complex_why is None:
        try:
            lex = shlex.shlex(command.strip(), posix=True, punctuation_chars=True)
            lex.commenters = ""
            lex.whitespace_split = True
            words = list(lex)
        except ValueError:
            complex_why = "引號不成對"
    if complex_why:
        if PROTECTED_TEXT.search(command):
            return "deny", f"{complex_why}且提到保護路徑"
        return "w2", complex_why
    results, current, i = [], [], 0

    def flush():
        if current:
            results.append(classify_simple(list(current)))
            current.clear()

    while i < len(words):
        w = words[i]
        if w in OPERATORS:
            flush()
        elif w in REDIRECTS:
            if current and current[-1] in ("1", "2"):
                current.pop()
            target = words[i + 1] if i + 1 < len(words) else ""
            i += 1
            if w == ">&" and target in ("1", "2"):
                pass
            elif target == "/dev/null":
                pass
            elif w == "<":
                if is_secret(real(target)):
                    results.append(("deny", "讀取密鑰檔"))
            elif not os.path.isabs(os.path.expanduser(target.replace("$HOME", HOME))):
                results.append(("deny", "重導向到保護路徑") if under(real(target), PROTECTED) else ("w2", "重導向到相對路徑"))
            else:
                results.append(zone_write(real(target)))
        elif w and set(w) <= set("();<>|&"):
            flush()
            results.append(("w2", f"複雜的 shell 語法 {w}"))
        else:
            current.append(w)
        i += 1
    flush()
    tier, reason = _worst(results)
    # A relative path after cd into a protected tree, or a protected workdir, must not slip through.
    if workdir:
        wd = real(workdir)
        if is_secret(wd) or (under(wd, PROTECTED) and tier != "auto"):
            return "deny", f"在保護目錄 {wd} 內執行非唯讀指令"
    if tier == "w2" and PROTECTED_TEXT.search(command) and re.search(r"\b(rm|mv|chmod|chown|truncate|dd|shred|ln|install|rsync|rename)\b", command):
        return "deny", f"修改保護路徑（{reason}）"
    return tier, reason


def classify_code(code):
    code = code or ""
    if SECRET_TEXT.search(code):
        return "deny", "程式提到憑證或密鑰"
    if PROTECTED_TEXT.search(code) and CODE_WRITE.search(code):
        return "deny", "程式提到保護路徑且含寫入或執行動作"
    return "w2", "execute_code 可執行任意程式"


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
        for t in targets:
            absolute = os.path.isabs(os.path.expanduser(str(t)))
            tier, reason = zone_write(real(str(t)))
            if tool == "patch" and tier == "auto":
                tier, reason = "w2", f"patch 修改檔案 {t}"
            if not absolute and tier == "auto":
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
