import asyncio, json, os, urllib.request
for l in open(os.path.expanduser("~/.config/mcp-gateway/env")):
    if l.startswith("MCP_GW_TOKEN_PROBE="): tok = l.split("=", 1)[1].strip().strip("'\"")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
H = {"Authorization": "Bearer " + tok}
def ptok(tools):
    body = {"model": "qwen-local", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
    if tools: body["tools"] = [{"type": "function", "function": t} for t in tools]
    r = urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=300))["usage"]["prompt_tokens"]
def ntok(tools): return ptok(tools) - BASE
BASE = ptok([])
async def main():
    out = {"groups": {}}
    for g in ("knowledge", "web-read", "create", "game", "desktop", "real"):
        async with Client(StreamableHttpTransport(f"http://127.0.0.1:8770/mcp/{g}", headers=H)) as c:
            ts = await c.list_tools()
            tools = [{"name": t.name, "description": t.description or "", "parameters": getattr(t, "input_schema", None) or getattr(t, "inputSchema", None)} for t in ts]
            out["groups"][g] = {"tools": len(tools), "tokens": ntok(tools)}
    out["profiles"] = {"real (knowledge+web-read+real)": sum(out["groups"][g]["tokens"] for g in ("knowledge", "web-read", "real")),
                       "full (all six groups)": sum(v["tokens"] for v in out["groups"].values())}
    print(json.dumps(out, indent=1)); json.dump(out, open("result_tokens_mcp.json", "w"), indent=1)
asyncio.run(main())
