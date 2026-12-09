import asyncio, os, sys, json
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
tok = os.environ["MCP_GW_TOKEN_PROBE"]
async def call(group, tool, args):
    async with Client(StreamableHttpTransport(f"http://127.0.0.1:8770/mcp/{group}", headers={"Authorization": f"Bearer {tok}"})) as c:
        if tool == "__list__": return [t.name for t in await c.list_tools()]
        r = await c.call_tool(tool, args, raise_on_error=False)
        return {"is_error": r.is_error, "text": "".join(getattr(x, "text", "") for x in r.content)[:300]}
if __name__ == "__main__":
    print(json.dumps(asyncio.run(call(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {})), ensure_ascii=False))
