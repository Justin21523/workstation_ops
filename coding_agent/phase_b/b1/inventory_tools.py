import asyncio, json, sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
SERVERS = {
 "rag": ("/mnt/c/ai_tools/rag/rag-mcp/rag-mcp", []),
 "web(pw-mcp-gated)": ("/mnt/c/ai_tools/agent/playwright/pw-mcp-gated", ["--client", "b1-inventory"]),
 "kwin(kwin-mcp-audit)": ("/mnt/c/ai_tools/agent/kwin-mcp/kwin-mcp-audit", ["--client", "b1-inventory", "--screenshot-images"]),
}
async def one(name, cmd, args):
    async with Client(StdioTransport(cmd, args)) as c:
        tools = await c.list_tools()
        spec = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in tools]
        json.dump(spec, open(f"/tmp/spec_{name.split('(')[0]}.json","w"), ensure_ascii=False); return {"server": name, "tools": len(spec), "names": [t["name"] for t in spec], "schema_json_chars": len(json.dumps(spec, ensure_ascii=False))}
async def main():
    out = []
    for n, (c, a) in SERVERS.items():
        try: out.append(await asyncio.wait_for(one(n, c, a), 120))
        except Exception as e: out.append({"server": n, "error": repr(e)[:200]})
    print(json.dumps(out, ensure_ascii=False, indent=1))
asyncio.run(main())
