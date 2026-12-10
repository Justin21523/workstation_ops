"""C2F 4h: create/game representative calls through the gateway (read-only)."""
import asyncio, json, os
for l in open(os.path.expanduser("~/.config/mcp-gateway/env")):
    if l.startswith("MCP_GW_TOKEN_PROBE="): tok = l.split("=", 1)[1].strip().strip("'\"")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
H = {"Authorization": "Bearer " + tok}
async def main():
    out = {}
    for grp, call in (("create", ("scene_info", {})), ("game", ("godot_check", {"project": "/mnt/c/ai_projects/.agent_targets/godot_repo", "frames": 30}))):
        async with Client(StreamableHttpTransport(f"http://127.0.0.1:8770/mcp/{grp}", headers=H)) as c:
            tools = [t.name for t in await c.list_tools()]
            try:
                r = await asyncio.wait_for(c.call_tool(call[0], call[1], raise_on_error=False), 120)
                out[grp] = {"tools": tools, "call": call[0], "is_error": r.is_error, "text": "".join(getattr(x, "text", "") for x in r.content)[:300]}
            except Exception as e:
                out[grp] = {"tools": tools, "call": call[0], "exc": repr(e)[:200]}
    out["ok"] = all(("exc" not in out[g]) and (not out[g].get("is_error")) and out[g]["tools"] for g in ("create", "game"))
    print(json.dumps(out, ensure_ascii=False, indent=1)); json.dump(out, open("result_4h_create_game.json", "w"), ensure_ascii=False, indent=1)
asyncio.run(main())
