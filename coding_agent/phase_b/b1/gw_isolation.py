"""B1b step 3: two clients (different Bearer tokens) browse different URLs at the same time; each re-reads its own page
(snapshot via the read-only group) and must still see its own URL. 3 rounds, URLs swapped each round."""
import asyncio, os, sys, json, re, time
sys.path.insert(0, "/mnt/c/ai_tools/mcp-gateway")
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
URLS = ["https://example.com/", "https://example.org/"]
def cl(env, grp): return Client(StreamableHttpTransport(f"http://127.0.0.1:8770/mcp/{grp}", headers={"Authorization": "Bearer " + os.environ[env]}))
async def txt(c, tool, a):
    r = await c.call_tool(tool, a, raise_on_error=False)
    return "".join(getattr(x, "text", "") for x in r.content)
async def worker(env, url, rnd, barrier):
    out = {"client": env, "want": url}
    async with cl(env, "web-read") as c:
        await barrier.wait()
        await txt(c, "browser_navigate", {"url": url})
        await asyncio.sleep(1.0)                       # let the other client navigate meanwhile
        t = await txt(c, "browser_tabs", {"action": "list"})
        m = re.search(r"https?://[^\s)\]]+", t)
        out["seen"] = m.group(0) if m else t[:120]
        out["title"] = (re.search(r"Example Domain", t) and "Example Domain") or "?"
        await asyncio.sleep(1.5)
        t2 = await txt(c, "browser_snapshot", {})
        out["snapshot_has_url"] = url.rstrip("/") in t2 or "Example Domain" in t2
    out["ok"] = out["seen"].rstrip("/") == url.rstrip("/")
    return out
async def main():
    res = []
    for rnd in range(3):
        b = asyncio.Barrier(2)
        order = URLS if rnd % 2 == 0 else URLS[::-1]
        r = await asyncio.gather(worker("MCP_GW_TOKEN_PROBE", order[0], rnd, b), worker("MCP_GW_TOKEN_OPENCODE", order[1], rnd, b))
        res.append({"round": rnd + 1, "clients": r, "isolated": all(x["ok"] for x in r)}); print(json.dumps(res[-1], ensure_ascii=False))
    print("ALL_ISOLATED" if all(x["isolated"] for x in res) else "CROSSTALK")
    json.dump(res, open(os.environ.get("OUT", "/dev/null"), "w"), indent=1, ensure_ascii=False)
asyncio.run(main())
