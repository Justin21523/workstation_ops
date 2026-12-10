"""Tiny stdio MCP client for real_gate.py (tests only)."""
import subprocess, json, os, time, base64
GATE = "/mnt/c/ai_tools/real-desktop/real_gate.py"
class Gate:
    def __init__(self, client="c2-test", notify=False, env=None):
        e = dict(os.environ); e["REAL_GATE_NOTIFY"] = "1" if notify else "0"; e.update(env or {})
        self.p = subprocess.Popen(["/usr/bin/python3", GATE, "--client", client], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=e)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    def rpc(self, m, pr=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": m, "params": pr or {}}) + "\n"); self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())["result"]
    def tools(self): return self.rpc("tools/list")["tools"]
    def call(self, name, **a):
        r = self.rpc("tools/call", {"name": name, "arguments": a})
        txt = " ".join(c.get("text", "") for c in r["content"] if c["type"] == "text")
        img = [c for c in r["content"] if c["type"] == "image"]
        return {"ok": not r.get("isError"), "text": txt, "image": base64.b64decode(img[0]["data"]) if img else None}
    def close(self):
        try: self.p.terminate(); self.p.wait(5)
        except Exception: self.p.kill()
