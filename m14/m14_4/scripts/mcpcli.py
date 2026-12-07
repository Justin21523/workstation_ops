"""tiny stdio MCP client for tests: mcpcli.py <tool> '<json args>' ...  (one server process, calls in order)"""
import subprocess, sys, json, time
p = subprocess.Popen(["/mnt/c/ai_tools/rag/rag-mcp/rag-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
def rpc(i, method, params=None):
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n"); p.stdin.flush(); return json.loads(p.stdout.readline())
r = rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
print("init:", r["result"]["serverInfo"])
a = sys.argv[1:]; i = 2
while a:
    t0 = time.time(); r = rpc(i, "tools/call", {"name": a[0], "arguments": json.loads(a[1])}); i += 1; dt = time.time() - t0
    res = r.get("result", {}); txt = res.get("content", [{}])[0].get("text", str(r)); 
    try: j = json.loads(txt)
    except Exception: j = txt
    print(f"== {a[0]} {a[1][:80]}  isError={res.get('isError')}  {dt:.3f}s")
    if isinstance(j, dict) and "results" in j:
        print("  mode", j["mode"], "rerank", j.get("rerank_applied"), j.get("notes"), j.get("timing"))
        for h in j["results"]: print("   ", h["score"], h["media_type"], h["file_path"].split("/")[-1], h.get("timestamp_start"), h.get("timestamp_end"), h.get("speaker_id"), h["truth_scope"], h["chunk_id"])
    else: print(json.dumps(j, ensure_ascii=False)[:900])
    a = a[2:]
p.stdin.close(); p.wait(5)
