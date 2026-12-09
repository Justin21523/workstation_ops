"""Shared stdio client for the media tests: launches blender_mcp.py (media tools enabled via env) like the gateway does."""
import asyncio, json, os, sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
ENV = {"HOME": os.path.expanduser("~"), "PATH": os.environ["PATH"], "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}", "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{os.getuid()}/bus", "BLENDER_MCP_MEDIA": "1"}
def client(name="probe"):
    return Client(StdioTransport("/mnt/c/ai_tools/mcp-gateway/venv/bin/python", ["/mnt/c/ai_tools/mcp-create/blender_mcp.py", "--client", name], env=ENV))
async def call(c, tool, args):
    r = await c.call_tool(tool, args, raise_on_error=False)
    return json.loads("".join(getattr(x, "text", "") for x in r.content))
async def final(c, res, every=3, limit=600):
    """If a ticket came back, poll read_log(ticket) until done/failed."""
    import time
    t0 = time.time()
    while res.get("ticket") and res.get("status") in ("queued", "running") and time.time() - t0 < limit:
        await asyncio.sleep(every); res = await call(c, "read_log", {"ticket": res["ticket"]})
    return res
