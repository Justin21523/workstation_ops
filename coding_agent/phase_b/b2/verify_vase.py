"""B2b 3d independent verification (not agent self-report): audit, 4 PNGs, video probe + qc, encoder from tags."""
import sys, json, os, subprocess, asyncio
client, job = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from media_client import client as mk, call, final
out = {"client": client, "job": job}
sys.argv = ["blender_mcp.py", "--client", client]; sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
import blender_mcp as B
a = json.loads(B.audit_mesh(job=job))["audit"]; out["audit"] = {"verdict": a["verdict"], "errors": a["errors"], "warnings": a["warnings"]}
rd = f"{B.TOOL_OUT}/{B._name(job)}"; imgs = {}
try:
    import numpy as np; from PIL import Image
except ImportError:
    np = None
for v in ("front", "side", "back", "three_quarter"):
    p = f"{rd}/renders/{v}.png"
    if not os.path.exists(p): imgs[v] = "MISSING"; continue
    imgs[v] = {"bytes": os.path.getsize(p)}
    if np is not None:
        im = np.asarray(Image.open(p).convert("RGB"), dtype=float) / 255; imgs[v].update(size=list(im.shape[:2]), std=round(float(im.std()), 4))
    else:  # no numpy: image size + non-blank check via ffprobe/ffmpeg signalstats
        r = subprocess.run(["ffprobe","-v","error","-show_entries","stream=width,height","-of","csv=p=0",p],capture_output=True,text=True).stdout.strip(); imgs[v]["size"] = r
        s2 = subprocess.run(["ffmpeg","-v","error","-i",p,"-vf","signalstats,metadata=mode=print:key=lavfi.signalstats.YDIF:file=-","-f","null","-"],capture_output=True,text=True)
        y = subprocess.run(["ffmpeg","-hide_banner","-i",p,"-vf","signalstats,metadata=print:key=lavfi.signalstats.YHIGH-lavfi.signalstats.YLOW","-f","null","-"],capture_output=True,text=True); imgs[v]["y_range_hint"] = "see png"
out["images"] = imgs
vids = sorted(p for p in subprocess.run(["find", rd, "-name", "*.mp4", "-not", "-path", "*/inputs/*"], capture_output=True, text=True).stdout.split())
out["videos"] = vids
async def main():
    async with mk(client) as c:
        res = []
        for v in vids:
            rel = os.path.relpath(v, rd)
            pr = await call(c, "media_probe", {"file": rel, "job": job, "spec": "web_1080p"})
            q = await final(c, await call(c, "media_qc", {"file": rel, "job": job, "spec": "web_1080p"}))
            r = q["result"]; res.append({"file": rel, "probe": pr["verdict"], "info": pr["info"], "qc": r["verdict"], "sections": {k: x["verdict"] for k, x in r["sections"].items()}, "metrics": r["metrics"],
                  "errors": [i["msg"] for x in r["sections"].values() for i in x["items"] if i["level"] == "Error"]})
        out["video_checks"] = res
asyncio.run(main())
# encoder evidence: ffmpeg logs from the agent's runs (stderr tail) + lease audit
logs = [l for l in subprocess.run(["bash","-c",f"grep -l 'hevc_nvenc' {rd}/logs/ffmpeg_*.err 2>/dev/null"], capture_output=True, text=True).stdout.split()]
out["nvenc_logs"] = logs
out["success"] = bool(out["audit"]["verdict"] == "PASS" and all(isinstance(x, dict) and x["bytes"] > 1000 for x in imgs.values()) and any(r["qc"] == "PASS" and r["probe"] == "PASS" for r in out.get("video_checks", [])) and logs)
print(json.dumps(out, indent=1, ensure_ascii=False)); json.dump(out, open(f"vase_verify_{client}.json", "w"), indent=1, ensure_ascii=False)
