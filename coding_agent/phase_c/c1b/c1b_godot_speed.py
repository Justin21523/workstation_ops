import asyncio, json, sys, statistics
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2")
from game_client import client, call, final
R = "/mnt/c/ai_projects/.agent_targets/godot_repo"
async def one(c, mode):
    import time; t0=time.time()
    r = await final(c, await call(c, "godot_screenshot", {"project": R, "job": "det", "frames": 30, "renderer": mode}))
    return {"mode": r["renderer"]["mode"], "adapter": r["renderer"].get("adapter"), "seconds": round(time.time()-t0, 2), "verdict": r["verdict"], "checks": r["checks"], "shot": r["screenshot"]}
async def main():
    out = {"igpu": [], "software": []}
    async with client("probe") as c:
        for _ in range(3):
            out["igpu"].append(await one(c, "igpu"))
        for _ in range(3):
            out["software"].append(await one(c, "software"))
    for k in out: print(k, [x["seconds"] for x in out[k]], out[k][0]["mode"], out[k][0]["adapter"])
    out["median_s"] = {k: statistics.median(x["seconds"] for x in out[k]) for k in ("igpu", "software")}
    json.dump(out, open("/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1b/c1b_godot_speed.json", "w"), indent=1, ensure_ascii=False)
asyncio.run(main())
