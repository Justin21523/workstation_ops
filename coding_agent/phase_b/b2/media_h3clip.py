import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from media_client import client, call, final
SRC="/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/videos/canonical/ep_50b088e32eec4fcf8f01b84c69549966/clip_000001.mp4"
async def main():
    async with client("probe") as c:
        imp=await call(c,"media_import",{"src":SRC,"job":"real2"}); rel="inputs/"+os.path.basename(imp["file"])
        out={}
        for sp in ("h3_preview","h3_clip"):
            q=await final(c,await call(c,"media_qc",{"file":rel,"job":"real2","spec":sp})); r=q["result"]
            out[sp]={"verdict":r["verdict"],"sections":{k:v["verdict"] for k,v in r["sections"].items()},"metrics":r["metrics"],
                     "warnings":[i for v in r["sections"].values() for i in v["items"] if i["level"]=="Warning"],"errors":[i["msg"] for v in r["sections"].values() for i in v["items"] if i["level"]=="Error"]}
        print(json.dumps(out,ensure_ascii=False,indent=1)); json.dump(out,open("media_h3clip.json","w"),indent=1,ensure_ascii=False)
asyncio.run(main())
