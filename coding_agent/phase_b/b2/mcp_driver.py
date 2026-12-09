"""Direct stdio test driver for blender_mcp.py (and later through the gateway): python mcp_driver.py <cmd...>"""
import asyncio, json, sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
async def main():
    client = sys.argv[1]; steps = json.loads(sys.argv[2])
    async with Client(StdioTransport("/mnt/c/ai_tools/mcp-gateway/venv/bin/python", ["/mnt/c/ai_tools/mcp-create/blender_mcp.py", "--client", client])) as c:
        print("TOOLS", [t.name for t in await c.list_tools()])
        for tool, args in steps:
            if "script_file" in args: args["script"] = open(args.pop("script_file")).read()
            r = await c.call_tool(tool, args, raise_on_error=False)
            print("==", tool, args.get("job"), json.dumps(json.loads("".join(x.text for x in r.content)), ensure_ascii=False)[:1800])
asyncio.run(main())
