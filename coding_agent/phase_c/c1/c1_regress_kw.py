"""C1 5e regression: knowledge and web-read each get one representative call through the gateway."""
import asyncio, json, os
for l in open(os.path.expanduser("~/.config/mcp-gateway/env")):
    if l.startswith("MCP_GW_TOKEN_PROBE="): tok = l.split("=", 1)[1].strip().strip("'\"")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
H = {"Authorization": "Bearer " + tok}
async def main():
    out = {}
    async with Client(StreamableHttpTransport("http://127.0.0.1:8770/mcp/knowledge", headers=H)) as c:
        tools = [t.name for t in await c.list_tools()]; out["knowledge_tools"] = tools
        q = next((t for t in tools if "search" in t or "query" in t), tools[0])
        r = await c.call_tool(q, {"query": "agent-exec 沙盒", "top_k": 2} if "search" in q else {"query": "agent-exec 沙盒"}, raise_on_error=False)
        out["knowledge_call"] = {"tool": q, "is_error": r.is_error, "text": "".join(getattr(x, "text", "") for x in r.content)[:200]}
    async with Client(StreamableHttpTransport("http://127.0.0.1:8770/mcp/web-read", headers=H)) as c:
        tools = [t.name for t in await c.list_tools()]; out["web_read_tools"] = tools
        r = await c.call_tool("browser_navigate", {"url": "https://example.com/"}, raise_on_error=False)
        txt = "".join(getattr(x, "text", "") for x in r.content); out["web_read_navigate"] = {"is_error": r.is_error, "has_example_domain": "Example Domain" in txt}
        await c.call_tool("browser_close", {}, raise_on_error=False)
    out["ok"] = (not out["knowledge_call"]["is_error"]) and out["web_read_navigate"]["has_example_domain"] and len(out["web_read_tools"]) == 8 and len(out["knowledge_tools"]) == 4
    print(json.dumps(out, ensure_ascii=False, indent=1)[:1500]); json.dump(out, open("c1_regress_kw.json", "w"), ensure_ascii=False, indent=1)
asyncio.run(main())
