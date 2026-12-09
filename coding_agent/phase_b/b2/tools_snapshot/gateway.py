#!/usr/bin/env python3
"""mcp-gateway: local Streamable-HTTP MCP gateway (FastMCP 4.2.7 proxies).
  http://127.0.0.1:8770/mcp/knowledge -> rag-mcp (stdio, read-only; gpu-lease behaviour unchanged)
  http://127.0.0.1:8770/mcp/web       -> pw-mcp-gated (stdio; W2 gate + sandbox; raw playwright is NOT exposed)
  http://127.0.0.1:8770/mcp/create    -> blender_mcp.py (B2a; 6 tools; agent-exec sandbox, render under gpu-lease BATCH on the RTX 5080)
  http://127.0.0.1:8770/mcp/web-read  -> same backend, but only the read-only tools in WEB_READ_TOOLS are listed/callable
Backends are lazy and per client: each Bearer token gets its own pw-mcp-gated instance (own browser, own W2 state);
the knowledge backend (rag-mcp, stateless) is also one instance per client. A dead backend (agent-run --timeout) is respawned on next use.
Auth: per-client Bearer tokens (env MCP_GW_TOKEN_<CLIENT>), loaded from the systemd EnvironmentFile (never logged).
Audit: one JSONL line per tools/call in /mnt/c/ai_projects/agent_audit/gateway_YYYYMMDD.jsonl:
  ts, client, group, tool, args_sha256, duration_ms, ok  (argument text is never written)."""
import asyncio, hashlib, hmac, json, os, sys, time
sys.dont_write_bytecode = True
import uvicorn
from fastmcp import Client
from fastmcp.exceptions import ToolError
from fastmcp.client.transports import StdioTransport
from fastmcp.server.providers.proxy import FastMCPProxy
from fastmcp.server.middleware import Middleware as FMiddleware
from fastmcp.server.dependencies import get_http_request
from fastmcp.utilities.lifespan import combine_lifespans
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from contextlib import asynccontextmanager

HOST, PORT = "127.0.0.1", int(os.environ.get("MCP_GW_PORT", "8770"))
AUDIT_DIR = os.environ.get("MCP_GW_AUDIT_DIR", "/mnt/c/ai_projects/agent_audit")
TOKENS = {}  # token -> client name
for k, v in os.environ.items():
    if k.startswith("MCP_GW_TOKEN_") and v:
        TOKENS[v] = k[len("MCP_GW_TOKEN_"):].lower().replace("_", "-")
if not TOKENS:
    sys.exit("mcp-gateway: no MCP_GW_TOKEN_* in environment")

# MCP stdio transports pass only a minimal environment to the child; rag-mcp spawns its query worker with
# `systemd-run --user --scope`, which needs the user-bus variables (found in B1: rag_search failed with "worker exited rc=1").
_UID = os.getuid()
BACKEND_ENV = {"HOME": os.path.expanduser("~"), "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
               "XDG_RUNTIME_DIR": f"/run/user/{_UID}", "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{_UID}/bus"}
BACKEND_CMD = {
    "knowledge": ("/mnt/c/ai_tools/rag/rag-mcp/rag-mcp", []),
    "web": ("/mnt/c/ai_tools/agent/playwright/pw-mcp-gated", ["--client"]),   # client name appended per instance
    "create": ("/mnt/c/ai_tools/mcp-create/blender_mcp.py", ["--client"]),     # B2a: Blender (sandbox + gpu-lease), one per client
}
POOL = {}   # (backend, client) -> Client (persistent stdio subprocess, keep_alive)
LAST = {}   # (backend, client) -> last activity (monotonic); INFLIGHT: running tool calls per key
INFLIGHT = {}
IDLE_SECONDS = float(os.environ.get("MCP_GW_IDLE_SECONDS", "600"))   # B2a: idle backends of REAPABLE kinds are closed, respawned on next use
REAPABLE = {"web", "create"}
GROUP_BACKEND = {"knowledge": "knowledge", "web": "web", "web-read": "web", "create": "create"}
WEB_READ_TOOLS = {"browser_navigate", "browser_navigate_back", "browser_snapshot", "browser_take_screenshot",
                  "browser_find", "browser_wait_for", "browser_tabs", "browser_close"}


def current_client():
    try:
        return get_http_request().scope.get("mcp_client", "unknown")
    except Exception:
        return "unknown"


def backend_client(backend):
    name = current_client()
    key = (backend, name)
    LAST[key] = time.monotonic()
    if key not in POOL:
        cmd, args = BACKEND_CMD[backend]
        args = args + ["gw-" + name] if backend == "web" else (args + [name] if backend == "create" else args)
        POOL[key] = Client(StdioTransport(cmd, args, env=BACKEND_ENV))
    return POOL[key]


def audit(rec):
    try:
        os.makedirs(AUDIT_DIR, exist_ok=True)
        with open(f"{AUDIT_DIR}/gateway_{time.strftime('%Y%m%d')}.jsonl", "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        print("audit write failed:", e, file=sys.stderr)


class AuditMW(FMiddleware):
    def __init__(self, group, allow=None):
        self.group = group; self.allow = allow

    async def on_list_tools(self, context, call_next):
        tools = await call_next(context)
        return [t for t in tools if t.name in self.allow] if self.allow is not None else tools

    async def on_call_tool(self, context, call_next):
        t0 = time.time(); ok = False
        try:
            client = get_http_request().scope.get("mcp_client", "?")
        except Exception:
            client = "?"
        args = getattr(context.message, "arguments", None) or {}
        if self.allow is not None and getattr(context.message, "name", "") not in self.allow:
            audit({"ts": round(t0, 3), "iso": time.strftime("%FT%T", time.localtime(t0)), "client": client, "group": self.group,
                   "tool": getattr(context.message, "name", "?"), "args_sha256": "-", "duration_ms": 0, "ok": False, "denied": "not in read-only set"})
            raise ToolError(f"tool not available in group {self.group} (read-only)")
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        key = (GROUP_BACKEND.get(self.group, self.group), client)
        INFLIGHT[key] = INFLIGHT.get(key, 0) + 1
        try:
            res = await call_next(context)
            ok = not getattr(res, "is_error", False)
            return res
        finally:
            INFLIGHT[key] = INFLIGHT.get(key, 1) - 1; LAST[key] = time.monotonic()
            audit({"ts": round(t0, 3), "iso": time.strftime("%FT%T", time.localtime(t0)), "client": client, "group": self.group,
                   "tool": getattr(context.message, "name", "?"), "args_sha256": digest, "duration_ms": int((time.time() - t0) * 1000), "ok": ok})


def make_proxy(group, backend, allow=None):
    p = FastMCPProxy(client_factory=lambda: backend_client(backend), name=f"gateway-{group}")
    p.add_middleware(AuditMW(group, allow))
    return p


class AuthASGI:
    def __init__(self, app): self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        auth = dict(scope["headers"]).get(b"authorization", b"").decode()
        client = None
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
            for t, name in TOKENS.items():
                if hmac.compare_digest(t, tok): client = name
        if client is None:
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        scope["mcp_client"] = client
        return await self.app(scope, receive, send)


async def reaper():
    while True:
        await asyncio.sleep(max(1.0, min(30.0, IDLE_SECONDS / 4)))
        now = time.monotonic()
        for key in list(POOL):
            if key[0] in REAPABLE and INFLIGHT.get(key, 0) <= 0 and now - LAST.get(key, now) > IDLE_SECONDS:
                c = POOL.pop(key, None)
                try:
                    if c is not None: await c.close()
                except Exception as e:
                    print("reaper close failed:", key, repr(e)[:100], file=sys.stderr)
                audit({"ts": round(time.time(), 3), "iso": time.strftime("%FT%T"), "client": key[1], "group": key[0], "tool": "_idle_reap",
                       "args_sha256": "-", "duration_ms": 0, "ok": True, "idle_s": int(now - LAST.get(key, now))})


@asynccontextmanager
async def backends(app):
    task = asyncio.create_task(reaper())
    try:
        yield
    finally:
        task.cancel()
        for c in list(POOL.values()):
            try: await c.close()
            except Exception: pass


k_app = make_proxy("knowledge", "knowledge").http_app(path="/mcp/knowledge", stateless_http=True)
w_app = make_proxy("web", "web").http_app(path="/mcp/web", stateless_http=True)
c_app = make_proxy("create", "create").http_app(path="/mcp/create", stateless_http=True)
r_app = make_proxy("web-read", "web", WEB_READ_TOOLS).http_app(path="/mcp/web-read", stateless_http=True)
inner = Starlette(routes=[*k_app.routes, *w_app.routes, *r_app.routes, *c_app.routes],
                  lifespan=combine_lifespans(backends, k_app.lifespan, w_app.lifespan, r_app.lifespan, c_app.lifespan))
app = AuthASGI(inner)

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning", lifespan="on")
