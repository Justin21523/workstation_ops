"""Test harness for M17 D2: drives kwin-mcp inside the SAME agent-exec sandbox command that desktop_mcp uses, but speaks MCP directly
(no tool/launch allow-list), so the verification can open Dolphin/Konsole/System Settings and a target app.  Production whitelist is untouched.
Job dir: tool_out/desktop-d2test-main (same ACL handling as desktop_mcp)."""
import base64, io, json, os, subprocess, sys, threading, time
sys.path.insert(0, "/mnt/c/ai_tools/mcp-desktop")
from desktop_access import reconcile
NAME = "desktop-d2test-main"; JD = f"/mnt/c/ai_projects/agent_work/tool_out/{NAME}"


class Sbx:
    def __init__(self, timeout=1800, extra_env=None):
        subprocess.run([sys.executable, "/mnt/c/ai_tools/mcp-desktop/appearance_snapshot.py"], check=True, capture_output=True)
        if not os.path.isdir(JD):
            os.makedirs(JD, exist_ok=True); subprocess.run(["setfacl", "-d", "-m", "u:agent:rwx", JD]); subprocess.run(["setfacl", "-m", "u:agent:---", JD])
        reconcile(NAME, True)
        cmd = ["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", NAME, "--dri-igpu", "--timeout", str(timeout), "--", "/bin/bash", "/mnt/c/ai_tools/mcp-desktop/sandbox_inner.sh"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(f"{JD}/../d2test.stderr", "wb") if False else subprocess.DEVNULL, text=True, bufsize=1)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "d2", "version": "0"}})
        self.rpc("notifications/initialized", notify=True)

    def rpc(self, m, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": m, "params": params or {}}
        if not notify: self.n += 1; msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg) + "\n"); self.p.stdin.flush()
        if notify: return None
        while True:
            l = json.loads(self.p.stdout.readline())
            if l.get("id") == self.n: return l

    def call(self, tool, **args):
        r = self.rpc("tools/call", {"name": tool, "arguments": args}).get("result") or {}
        text = "\n".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        imgs = [base64.b64decode(c["data"]) for c in r.get("content", []) if c.get("type") == "image"]
        return text, imgs, bool(r.get("isError"))

    def close(self):
        try: self.p.terminate(); self.p.wait(10)
        except Exception: self.p.kill()
        reconcile(NAME, False)
