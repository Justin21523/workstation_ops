import asyncio, os, time, json
import gw_probe as g
async def timed(group, tool, args):
    t = time.time(); r = await g.call(group, tool, args); return {"group": group, "tool": tool, "sec": round(time.time() - t, 2), "is_error": r["is_error"] if isinstance(r, dict) else None}
async def main():
    t = time.time()
    res = await asyncio.gather(timed("knowledge", "rag_search", {"query": "H3 對白 QC 規則"}), timed("knowledge", "rag_keyword", {"text": "對白 QC"}), timed("web-read", "browser_navigate", {"url": "https://example.com"}))
    print(json.dumps({"wall_sec": round(time.time() - t, 2), "calls": res}, ensure_ascii=False))
asyncio.run(main())
