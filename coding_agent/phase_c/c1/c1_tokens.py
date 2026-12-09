"""C1 5e: tool-description tokens, same method as B1/B2: usage.prompt_tokens with tools minus without (local llama endpoint)."""
import asyncio, json, os, sys, urllib.request
for f in ("~/.config/mcp-gateway/env",):
    for l in open(os.path.expanduser(f)):
        if l.startswith("MCP_GW_TOKEN_PROBE="): os.environ["MCP_GW_TOKEN_PROBE"] = l.split("=", 1)[1].strip().strip("'\"")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport, StdioTransport
tok = os.environ["MCP_GW_TOKEN_PROBE"]
async def spec_http(g):
    async with Client(StreamableHttpTransport(f"http://127.0.0.1:8770/mcp/{g}", headers={"Authorization": "Bearer " + tok})) as c:
        return [{"name": t.name, "description": t.description or "", "parameters": t.inputSchema} for t in await c.list_tools()]
async def spec_kwin():
    async with Client(StdioTransport("/mnt/c/ai_tools/agent/kwin-mcp/kwin-mcp-audit", ["--client", "c1-inventory", "--screenshot-images"])) as c:
        return [{"name": t.name, "description": t.description or "", "parameters": t.inputSchema} for t in await c.list_tools()]
def ptok(tools):
    body = {"model": "qwen-local", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
    if tools: body["tools"] = [{"type": "function", "function": t} for t in tools]
    r = urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=300))["usage"]["prompt_tokens"]
async def main():
    S = {k: await spec_http(k) for k in ("knowledge", "web-read", "create", "game", "desktop")}; S["kwin"] = await spec_kwin()
    base = ptok([]); m = lambda *g: ptok([t for x in g for t in S[x]]) - base
    out = {"baseline_prompt_tokens": base, "tools_count": {k: len(v) for k, v in S.items()}, "single": {k: m(k) for k in S},
           "desktop_group_target": 3500,
           "desktop_profile_BEFORE_knowledge+web-read+kwin_direct": m("knowledge", "web-read", "kwin"),
           "desktop_profile_AFTER_knowledge+web-read+desktop_gateway": m("knowledge", "web-read", "desktop"),
           "other_profiles": {"coding": m("knowledge"), "interactive": m("knowledge", "web-read"), "create": m("knowledge", "create"), "game": m("knowledge", "game")},
           "desktop_tool_names": [t["name"] for t in S["desktop"]]}
    print(json.dumps(out, indent=1, ensure_ascii=False)); json.dump(out, open("c1_tokens.json", "w"), indent=1, ensure_ascii=False)
asyncio.run(main())
