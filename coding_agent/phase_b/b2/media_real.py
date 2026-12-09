import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from media_client import client, call, final
H="/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project"
FILES=[f"{H}/videos/canonical/ep_50b088e32eec4fcf8f01b84c69549966/clip_000001.mp4", f"{H}/exports/episodes/episode_0178/b05f6feb-dde0-4fb2-8ee9-c4722680effc/preview.mp4"]
async def main():
    out=[]
    async with client() as c:
        tools=await c.list_tools()
        tj=json.dumps([{"name":t.name,"description":t.description,"input_schema":t.inputSchema} for t in tools],ensure_ascii=False)
        print("tools:",[t.name for t in tools],"chars",len(tj))
        open("create_group_tools_b2b.json","w").write(tj)
        for f in FILES:
            imp=await call(c,"media_import",{"src":f,"job":"real"})
            rel="inputs/"+os.path.basename(imp["file"])
            pr=await call(c,"media_probe",{"file":rel,"job":"real","spec":"h3_preview"})
            q=await final(c,await call(c,"media_qc",{"file":rel,"job":"real","spec":"h3_preview"}))
            r=q["result"]; row={"src":f.split("dev-project/")[1],"import":imp["ok"],"bytes":imp.get("bytes"),"probe":pr["verdict"],"probe_items":pr["items"],"qc":r["verdict"],
               "sections":{k:v["verdict"] for k,v in r["sections"].items()},"metrics":r["metrics"],"errors":[f'{k}: {i["msg"]} {({a:b for a,b in i.items() if a not in ("level","section","msg")})}' for k,v in r["sections"].items() for i in v["items"] if i["level"]=="Error"]}
            out.append(row); print(json.dumps(row,ensure_ascii=False,indent=1))
    json.dump(out,open("media_real.json","w"),indent=1,ensure_ascii=False)
asyncio.run(main())
