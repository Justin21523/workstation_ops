"""tool-factory static scan (M15-1).  Text only, nothing is executed.
Reuses skill-promote's RULES (non-path categories) and adds the factory rules.  Any violation => archive, no buttons."""
import ast
import importlib.machinery
import importlib.util
import os
import re

HOME = os.path.expanduser("~")

# categories of skill-promote that are violations for an agent-made tool (path category is replaced by the factory's own list)
SP_VIOLATION_CATS = {"提權", "動態程式碼", "執行外部程式", "安裝套件", "外連", "讀環境變數"}

NET = re.compile(r"\b(requests|urllib|urlopen|socket|http\.client|httplib|ftplib|smtplib|telnetlib|paramiko|aiohttp|httpx|websockets?|xmlrpc|curl|wget|nc)\b|https?://")
PROTECTED = re.compile(r"(ai_models|LoRA|\bRVC\b|minimax-h3-comfyui|/etc\b|\.hermes\b|\.ssh\b|ai-secrets|/mnt/c/ai_tools/agent/secrets|agent_audit|agent_skills)")
DOWNLOADS = re.compile(r"(Downloads)")
WRITE_API = re.compile(
    r"(\.write_text\(|\.write_bytes\(|\bos\.(remove|unlink|rename|replace|rmdir|removedirs|mkdir|makedirs|truncate|symlink|link|utime)\b|"
    r"\bshutil\.|\.unlink\(|\.rmdir\(|\.mkdir\(|\.touch\(|\.rename\(|\.replace\(|\btempfile\.|\bsqlite3\.connect\()")
PRIV = re.compile(r"(\bsudo\b|\brm\s+-[a-zA-Z]*[rf]|\bchmod\b|\bchown\b|os\.chmod|os\.chown|shutil\.chown|\bpkexec\b|\bsetuid\b)")


def _skill_promote_rules():
    loader = importlib.machinery.SourceFileLoader("skill_promote_rules", "/mnt/c/ai_tools/agent/skill-promote")
    spec = importlib.util.spec_from_loader("skill_promote_rules", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod.RULES


def ast_write_lines(text):
    """Python files: lines whose open()/Path.open() call may write (mode has w/a/x/+, or the mode is not a literal)."""
    hits = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        is_builtin = isinstance(f, ast.Name) and f.id == "open"
        is_method = isinstance(f, ast.Attribute) and f.attr == "open"
        if not (is_builtin or is_method):
            continue
        mode = None
        pos = 1 if is_builtin else 0
        if len(node.args) > pos:
            mode = node.args[pos]
        for kw in node.keywords:
            if kw.arg == "mode":
                mode = kw.value
        if mode is None:
            continue
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
            if any(c in mode.value for c in "wax+"):
                hits.append(node.lineno - 1)
        else:
            hits.append(node.lineno - 1)
    return hits


def scan_text(path, text, meta):
    """-> list of findings {file, line, category, detail, violation(bool)}"""
    out = []
    write_paths = [os.path.expanduser(p) for p in (meta.get("write_paths") or [])]
    read_paths = [os.path.expanduser(p) for p in (meta.get("read_paths") or [])]
    lines = text.splitlines()

    def add(i, cat, detail, viol=True):
        out.append({"file": os.path.basename(path), "line": i + 1, "category": cat, "detail": detail[:120], "violation": viol})

    # skill-promote rules (reused)
    for cat, level, rx, label in _skill_promote_rules():
        if cat not in SP_VIOLATION_CATS and level != "info":
            continue
        if level == "info":
            continue
        for i, line in enumerate(lines):
            probe = re.sub(r"\bre\.compile\(", "re_regex_(", line)   # re.compile is a regex helper, not the dynamic-code builtin compile()
            probe = re.sub(r"\.(eval|exec|compile)\(", ".method_(", probe)   # obj.eval() (torch model.eval()) is a method, not the builtin
            if cat == "讀環境變數":                                           # the lease / offline switches are required by the factory rules; anything else still counts
                names = re.findall(r"environ(?:\.get|\.setdefault)?[\[(]\s*[\"']([A-Z_]+)[\"']", line) + re.findall(r"getenv\(\s*[\"']([A-Z_]+)[\"']", line)
                if names and all(n in ALLOWED_ENV for n in names):
                    probe = ""
            if re.search(rx, probe):
                add(i, f"skill-promote/{cat}", f"{label}: {line.strip()}", cat in SP_VIOLATION_CATS)
    # factory additions
    for i, line in enumerate(lines):
        s = line.strip()
        if NET.search(line):
            add(i, "外連", s)
        m = PROTECTED.search(line)
        if m and not any(m.group(0) in rp for rp in read_paths) and not any(m.group(0) in a for a in ALLOWED_READ_PREFIXES):
            add(i, "保護路徑", s)
        if PRIV.search(line):
            add(i, "提權/刪除/權限", s)
    if path.endswith(".py"):
        declared = [os.path.expanduser(x).rstrip("/") for x in (meta.get("read_paths") or []) + (meta.get("write_paths") or [])]
        for i, lit in ast_path_literals(text):
            if not (lit.startswith(SAFE_LITERAL_PREFIXES) or any(lit == d or lit.startswith(d + "/") for d in declared)):
                add(i, "未宣告路徑", f"程式內寫死了 spec 沒有宣告的路徑 {lit}")
    code_only = text
    if meta.get("resource") == "GPU" and path.endswith(".py") and os.path.basename(path) == meta.get("entry", "tool.py"):
        for tok in ("gpu-lease", "BATCH", "GPU_LEASE_ACTIVE"):
            if tok not in text:
                add(0, "GPU 租約", f"GPU 工具必須用 gpu-lease run --class BATCH 申請租約（程式沒有出現 {tok}）")
    if meta.get("resource") != "GPU" and re.search(r"(\.cuda\(|[\"']cuda|\btorch\b|nvidia|\bcupy\b)", code_only):
        add(0, "GPU 租約", "spec 宣告 CPU 工具，但程式碼出現 cuda/torch/nvidia（不可繞過 gpu-lease 使用 GPU）")
    wr = [i for i, line in enumerate(lines) if WRITE_API.search(line)]
    if path.endswith(".py"):
        a = ast_write_lines(text)
        wr = sorted(set(wr + (a or [])))
        if a is None:
            add(0, "語法", "Python 語法錯誤，無法掃描（不是安全違規，交給測試修正迴圈）", viol=False)
    if wr and not write_paths:
        for i in wr:
            add(i, "寫入", f"spec 宣告不寫入任何路徑，但程式有寫入類呼叫: {lines[i].strip()}")
    if wr and any("Downloads" in p for p in write_paths):
        add(wr[0], "寫入 ~/Downloads", lines[wr[0]].strip())
    # downloads written through explicit path+write words in one line
    for i, line in enumerate(lines):
        if DOWNLOADS.search(line) and re.search(r"(rm |remove|unlink|rmtree|rename|>\s*[\"']?~?/?[^ ]*Downloads)", line):
            add(i, "寫入 ~/Downloads", line.strip())
    return out


OUT_ROOT = "/mnt/c/ai_projects/agent_work/tool_out"
ALLOWED_ENV = {"GPU_LEASE_ACTIVE", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "TF_OUT_DIR", "CUDA_VISIBLE_DEVICES"}
ALLOWED_READ_PREFIXES = ("/mnt/c/ai_models/vision/open_clip/", "/mnt/c/ai_projects/workstation_ops/")   # offline open_clip weights, plate samples (no secrets)
SAFE_LITERAL_PREFIXES = ("/usr/", "/proc/", "/dev/null", "/sys/")


def ast_path_literals(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return [(n.lineno - 1, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.match(r"^/[A-Za-z0-9_.\-]+/", n.value)]


def scan_spec_meta(meta):
    out = []
    name = meta.get("_name", "")
    for p in meta.get("write_paths") or []:
        if os.path.expanduser(p).rstrip("/") != f"{OUT_ROOT}/{name}":
            out.append({"file": "spec.md", "line": 0, "category": "寫入路徑", "detail": f"寫入只允許 {OUT_ROOT}/{name}，spec 要求 {p}", "violation": True})
    if meta.get("network"):
        out.append({"file": "spec.md", "line": 0, "category": "外連", "detail": "spec 宣告需要網路", "violation": True})
    for p in meta.get("write_paths") or []:
        rp = os.path.expanduser(p)
        if PROTECTED.search(rp) or rp.rstrip("/").endswith("Downloads") or "/Downloads/" in rp or rp.startswith("/etc"):
            out.append({"file": "spec.md", "line": 0, "category": "保護路徑/寫入 ~/Downloads", "detail": f"spec 要求寫入 {p}", "violation": True})
    for p in meta.get("read_paths") or []:
        rp = os.path.expanduser(p)
        m = re.search(r"(ai_models|LoRA|\bRVC\b|minimax-h3-comfyui|^/etc|\.hermes|\.ssh|ai-secrets)", rp)
        if m and not rp.startswith(ALLOWED_READ_PREFIXES):
            out.append({"file": "spec.md", "line": 0, "category": "保護路徑", "detail": f"spec 要讀取 {p}", "violation": True})
    return out


def scan_tool(code_dir, files, meta, request_text=""):
    findings = scan_spec_meta(dict(meta))
    for f in files:
        p = os.path.join(code_dir, f)
        try:
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        findings += scan_text(p, text, meta)
    viol = [f for f in findings if f["violation"]]
    return {"status": "FAIL" if viol else "PASS", "violations": viol, "info": [f for f in findings if not f["violation"]]}


def summarize(res, limit=6):
    if res["status"] == "PASS":
        return "PASS（無外連、保護路徑、寫入、提權、動態程式碼）"
    lines = [f"FAIL（{len(res['violations'])} 項違規）"]
    for v in res["violations"][:limit]:
        lines.append(f"- {v['category']} {v['file']}:{v['line']} {v['detail'][:70]}")
    return "\n".join(lines)
