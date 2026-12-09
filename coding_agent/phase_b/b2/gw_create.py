import asyncio, os, sys, json
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
async def call(tool, args, env="MCP_GW_TOKEN_PROBE"):
    async with Client(StreamableHttpTransport("http://127.0.0.1:8770/mcp/create", headers={"Authorization": "Bearer " + os.environ[env]})) as c:
        r = await c.call_tool(tool, args, raise_on_error=False)
        return json.loads("".join(getattr(x, "text", "") for x in r.content))
if __name__ == "__main__":
    print(json.dumps(asyncio.run(call(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {})), ensure_ascii=False))
