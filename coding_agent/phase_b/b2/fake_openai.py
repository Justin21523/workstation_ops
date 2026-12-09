"""Capture server for B2a-fix 4e: OpenAI-compatible /v1/chat/completions that records the tool names of every request and answers 'OK' (SSE or JSON)."""
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
LOG = sys.argv[1]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = json.dumps({"object": "list", "data": [{"id": "qwen-local", "object": "model"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        names = [t.get("function", {}).get("name") for t in req.get("tools", [])]
        open(LOG, "a").write(json.dumps({"ts": time.time(), "tools": names, "stream": bool(req.get("stream")), "n_messages": len(req.get("messages", []))}) + "\n")
        base = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "qwen-local"}
        if req.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            for ch in ({"delta": {"role": "assistant", "content": "OK"}, "index": 0, "finish_reason": None}, {"delta": {}, "index": 0, "finish_reason": "stop"}):
                self.wfile.write(("data: " + json.dumps({**base, "choices": [ch]}) + "\n\n").encode())
            self.wfile.write(("data: " + json.dumps({**base, "choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}) + "\n\ndata: [DONE]\n\n").encode()); self.wfile.flush()
        else:
            b = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "qwen-local", "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
ThreadingHTTPServer(("127.0.0.1", 8095), H).serve_forever()
