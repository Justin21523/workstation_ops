import asyncio, json
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
async def main():
    async with Client(StdioTransport("/mnt/c/ai_tools/rag/rag-mcp/rag-mcp", [])) as c:
        r = await c.call_tool("rag_search", {"query": "H3 對白 QC 規則"}, raise_on_error=False)
        print(r.is_error, "".join(getattr(x, "text", "") for x in r.content)[:500])
asyncio.run(main())
