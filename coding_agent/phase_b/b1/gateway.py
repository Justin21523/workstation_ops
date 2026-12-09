#!/usr/bin/env python3
"""mcp-gateway: local Streamable-HTTP MCP gateway (FastMCP 4.2.7 proxies).
  http://127.0.0.1:8770/mcp/knowledge -> rag-mcp (stdio, read-only; gpu-lease behaviour unchanged)
  http://127.0.0.1:8770/mcp/web       -> pw-mcp-gated (stdio; W2 gate + sandbox; raw playwright is NOT exposed)
Auth: per-client Bearer tokens (env MCP_GW_TOKEN_<CLIENT>), loaded from the systemd EnvironmentFile (never logged).
Audit: one JSONL line per tools/call in /mnt/c/ai_projects/agent_audit/gateway_YYYYMMDD.jsonl:
  ts, client, group, tool, args_sha256, duration_ms, ok  (argument text is never written)."""
import hashlib, hmac, json, os, sys, time
sys.dont_write_bytecode = True
import uvicorn
from fastmcp import Client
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
BACKENDS = {
    "knowledge": StdioTransport("/mnt/c/ai_tools/rag/rag-mcp/rag-mcp", [], env=BACKEND_ENV),
    "web": StdioTransport("/mnt/c/ai_tools/agent/playwright/pw-mcp-gated", ["--client", "gateway"], env=BACKEND_ENV),
}
CLIENTS = {g: Client(t) for g, t in BACKENDS.items()}   # one shared, persistent backend session per group


def audit(rec):
    try:
        os.makedirs(AUDIT_DIR, exist_ok=True)
        with open(f"{AUDIT_DIR}/gateway_{time.strftime('%Y%m%d')}.jsonl", "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        print("audit write failed:", e, file=sys.stderr)


class AuditMW(FMiddleware):
    def __init__(self, group): self.group = group

    async def on_call_tool(self, context, call_next):
        t0 = time.time(); ok = False
        try:
            client = get_http_request().scope.get("mcp_client", "?")
        except Exception:
            client = "?"
        args = getattr(context.message, "arguments", None) or {}
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        try:
            res = await call_next(context)
            ok = not getattr(res, "is_error", False)
            return res
        finally:
            audit({"ts": round(t0, 3), "iso": time.strftime("%FT%T", time.localtime(t0)), "client": client, "group": self.group,
                   "tool": getattr(context.message, "name", "?"), "args_sha256": digest, "duration_ms": int((time.time() - t0) * 1000), "ok": ok})


def make_proxy(group):
    p = FastMCPProxy(client_factory=lambda: CLIENTS[group], name=f"gateway-{group}")
    p.add_middleware(AuditMW(group))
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


@asynccontextmanager
async def backends(app):
    started = []
    try:
        for g, c in CLIENTS.items():
            await c.__aenter__(); started.append(c)
        yield
    finally:
        for c in reversed(started):
            try: await c.__aexit__(None, None, None)
            except Exception: pass


k_app = make_proxy("knowledge").http_app(path="/mcp/knowledge", stateless_http=True)
w_app = make_proxy("web").http_app(path="/mcp/web", stateless_http=True)
inner = Starlette(routes=[*k_app.routes, *w_app.routes], lifespan=combine_lifespans(backends, k_app.lifespan, w_app.lifespan))
app = AuthASGI(inner)

if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning", lifespan="on")
