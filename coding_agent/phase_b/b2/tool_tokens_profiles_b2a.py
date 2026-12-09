"""B1b step 5a: tool-description tokens per profile, same method as B1: usage.prompt_tokens with tools minus without
(OpenAI tools format, /v1/chat/completions on the local llama endpoint). Specs come from the gateway (knowledge, web-read, web)
and from kwin-mcp-audit directly (kwin is not behind the gateway)."""
import asyncio, json, os, sys, urllib.request
sys.path.insert(0, "/mnt/c/ai_tools/mcp-gateway")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport, StdioTransport
tok = os.environ["MCP_GW_TOKEN_PROBE"]
async def spec_http(g):
    async with Client(StreamableHttpTransport(f"http://127.0.0.1:8770/mcp/{g}", headers={"Authorization": "Bearer " + tok})) as c:
        return [{"name": t.name, "description": t.description or "", "parameters": t.inputSchema} for t in await c.list_tools()]
async def spec_kwin():
    async with Client(StdioTransport("/mnt/c/ai_tools/agent/kwin-mcp/kwin-mcp-audit", ["--client", "b1b-inventory", "--screenshot-images"])) as c:
        return [{"name": t.name, "description": t.description or "", "parameters": t.inputSchema} for t in await c.list_tools()]
def ptok(tools):
    body = {"model": "qwen-local", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
    if tools: body["tools"] = [{"type": "function", "function": t} for t in tools]
    r = urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=300))["usage"]["prompt_tokens"]
async def main():
    S = {"knowledge": await spec_http("knowledge"), "web-read": await spec_http("web-read"), "web": await spec_http("web"), "kwin": await spec_kwin(), "create": await spec_http("create")}
    base = ptok([])
    m = lambda *g: ptok([t for x in g for t in S[x]]) - base
    out = {"baseline_prompt_tokens": base, "tools_count": {k: len(v) for k, v in S.items()},
           "single": {k: m(k) for k in S},
           "profile": {"create": m("knowledge", "create"), "coding": m("knowledge"), "interactive": m("knowledge", "web-read"), "desktop": m("knowledge", "web-read", "kwin")},
           "b1_wiring_all": m("knowledge", "web", "kwin")}
    print(json.dumps(out, indent=1)); json.dump(out, open("tool_tokens_profiles_b2a.json", "w"), indent=1)
asyncio.run(main())
