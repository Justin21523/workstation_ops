"""C1: through the real gateway (HTTP /mcp/desktop, client 'probe'): tool list, denied tools are rejected and audited."""
import asyncio, glob, json, os, time
for l in open(os.path.expanduser("~/.config/mcp-gateway/env")):
    if l.startswith("MCP_GW_TOKEN_PROBE="): tok = l.split("=", 1)[1].strip().strip("'\"")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
AUD = "/mnt/c/ai_projects/agent_audit"
async def main():
    out = {}; t0 = time.time()
    async with Client(StreamableHttpTransport("http://127.0.0.1:8770/mcp/desktop", headers={"Authorization": "Bearer " + tok})) as c:
        names = [t.name for t in await c.list_tools()]; out["listed"] = names; out["listed_count"] = len(names)
        out["listed_has_forbidden"] = [n for n in names if n in ("dbus_call", "session_connect", "touch_tap", "touch_swipe", "touch_pinch", "touch_multi_swipe", "clipboard_get", "clipboard_set", "screenshot", "wayland_info")]
        res = {}
        for tool, args in (("dbus_call", {"service": "org.freedesktop.systemd1", "path": "/org/freedesktop/systemd1", "interface": "org.freedesktop.systemd1.Manager", "method": "StartTransientUnit"}),
                           ("session_connect", {"dbus_address": "unix:path=/run/user/1000/bus"}), ("touch_tap", {"x": 1, "y": 1}), ("launch_app", {"command": "konsole"}), ("launch_app", {"command": "sh -c id"})):
            try:
                r = await c.call_tool(tool, args, raise_on_error=False); txt = "".join(getattr(x, "text", "") for x in r.content)
                res[f"{tool}:{args.get('command','')}"] = {"is_error": r.is_error, "text": txt[:140]}
            except Exception as e: res[f"{tool}:{args.get('command','')}"] = {"is_error": True, "text": repr(e)[:140]}
        out["calls"] = res
    rows = [json.loads(l) for f in glob.glob(f"{AUD}/gateway_{time.strftime('%Y%m%d')}.jsonl") for l in open(f) if l.strip()]
    out["gateway_audit_denied"] = [{k: r.get(k) for k in ("client", "group", "tool", "ok", "denied")} for r in rows if r.get("group") == "desktop" and r.get("ts", 0) >= t0 - 1 and r.get("denied")]
    drows = [json.loads(l) for l in open(f"{AUD}/desktop_{time.strftime('%Y%m%d')}.jsonl") if l.strip()]
    out["desktop_audit_denied_launch"] = [{k: r.get(k) for k in ("client", "tool", "decision")} | {"cmd": (r.get("args") or {}).get("command")} for r in drows if r.get("client") == "probe" and r.get("decision") == "DENIED" and r.get("ts", 0) >= t0 - 1]
    out["ok"] = (out["listed_count"] == 13 and not out["listed_has_forbidden"] and all(v["is_error"] for v in out["calls"].values())
                 and {"dbus_call", "session_connect", "touch_tap"} <= {r["tool"] for r in out["gateway_audit_denied"]} and len(out["desktop_audit_denied_launch"]) == 2)
    print(json.dumps(out, ensure_ascii=False, indent=1)); json.dump(out, open("c1_gateway.json", "w"), ensure_ascii=False, indent=1)
asyncio.run(main())
