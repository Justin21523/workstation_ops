#!/usr/bin/env python3
"""B1 real-call test: each CLI does one knowledge query and one web read through the gateway. Sequential (one llama slot)."""
import json, os, subprocess, sys, time, glob
EV = os.path.dirname(os.path.abspath(__file__)); WD = "/tmp/b1_scratch"; os.makedirs(WD, exist_ok=True)
K = "請使用 knowledge 這組 MCP 工具（rag_search 或 rag_keyword）查詢：H3 對白 QC 的規則是什麼？用兩句話以內回答，並說明你呼叫了哪個工具。"
W = "請使用 web 這組 MCP 工具（browser_navigate）開啟 https://example.com ，然後只回答該頁面的標題（title）。"
def cmd(cli, p):
    return {"opencode": ["opencode", "run", "--attach", "http://127.0.0.1:4096", "--dir", WD, "--format", "json", p],
            "pi-local": ["pi-local", "-p", "--no-session", p], "omp-local": ["omp-local", "-p", "--no-session", p],
            "hermes-local": ["hermes-local", "-z", p],
            "claude-local": ["claude-local", "-p", p, "--allowedTools", "mcp__knowledge", "mcp__web"]}[cli]
def run(cli, p):
    env = dict(os.environ, CI="1", PWD=WD)
    if cli == "opencode":
        for l in open(os.path.expanduser("~/.config/opencode/server.env")):
            if l.startswith("OPENCODE_SERVER_PASSWORD="): env["OPENCODE_SERVER_PASSWORD"] = l.split("=", 1)[1].strip().strip("'\"")
    t = time.time()
    try:
        r = subprocess.run(cmd(cli, p), cwd=WD, capture_output=True, text=True, timeout=600, env=env, stdin=subprocess.DEVNULL); out, err, rc = r.stdout, r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        out, err, rc = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "TIMEOUT", -9
    return {"rc": rc, "seconds": round(time.time() - t, 1), "stdout": out[-12000:], "stderr": err[-300:]}
clis = sys.argv[1:] or ["opencode", "pi-local", "omp-local", "hermes-local", "claude-local"]
for c in clis:
    for kind, p in (("knowledge", K), ("web", W)):
        t0 = time.time(); r = run(c, p); r.update(cli=c, kind=kind, t0=t0)
        json.dump(r, open(f"{EV}/runs/{c}_{kind}.json", "w"), ensure_ascii=False, indent=1)
        print(c, kind, r["rc"], r["seconds"], flush=True)
print("ALLDONE", flush=True)
