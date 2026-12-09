"""Minimal MCP stdio driver for desktop_mcp (the launcher), used by the C1 acceptance scripts."""
import json, os, subprocess, time
LAUNCHER = "/mnt/c/ai_tools/mcp-desktop/desktop_mcp"
class Desktop:
    def __init__(self, client="c1-test", job="main", timeout=600, env=None):
        a = [LAUNCHER, "--client", client, "--job", job, "--timeout", str(timeout)]
        self.p = subprocess.Popen(a, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
        self.i = 0; self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "dd", "version": "1"}})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"); self.p.stdin.flush()
    def rpc(self, m, params=None):
        self.i += 1; self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.i, "method": m, "params": params or {}}) + "\n"); self.p.stdin.flush()
        while True:
            l = self.p.stdout.readline()
            if not l: raise EOFError("backend closed")
            r = json.loads(l)
            if r.get("id") == self.i: return r
    def tools(self): return self.rpc("tools/list")["result"]["tools"]
    def call(self, name, **args):
        t = time.time(); r = self.rpc("tools/call", {"name": name, "arguments": args}); res = r.get("result", {})
        txt = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        return {"ok": not res.get("isError") and "error" not in r, "text": txt, "seconds": round(time.time() - t, 2)}
    def close(self):
        try: self.p.stdin.close()
        except Exception: pass
        try: self.p.wait(30)
        except Exception: self.p.kill()
