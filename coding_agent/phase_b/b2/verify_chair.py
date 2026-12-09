"""B2a 4c independent verification (not the agent's self-report): re-audit, re-import the glb, check the four PNGs on disk."""
import sys, json, os
client, job = sys.argv[1], sys.argv[2]
sys.argv = ["blender_mcp.py", "--client", client]; sys.path.insert(0, "/mnt/c/ai_tools/mcp-create")
import blender_mcp as B
out = {"client": client, "job": job}
a = json.loads(B.audit_mesh(job=job))["audit"]; out["audit"] = {"verdict": a["verdict"], "errors": a["errors"], "warnings": a["warnings"], "objects": a["objects"], "items": [f'{i["level"]}:{i["dim"]}:{i["msg"]}' for i in a["items"]]}
e = json.loads(B.export(job=job, format="glb", name="verify"))["export"]; out["glb_reimport"] = e
rd = f"{B.TOOL_OUT}/{B._name(job)}/renders"; imgs = {}
try:
    import numpy as np; from PIL import Image
    for v in ("front", "side", "back", "three_quarter"):
        p = f"{rd}/{v}.png"
        if os.path.exists(p):
            im = np.asarray(Image.open(p).convert("RGB"), dtype=float) / 255; imgs[v] = {"bytes": os.path.getsize(p), "size": list(im.shape[:2]), "max": round(float(im.max()), 3), "std": round(float(im.std()), 4)}
        else: imgs[v] = "MISSING"
except ImportError:
    imgs = {v: ({"bytes": os.path.getsize(f"{rd}/{v}.png")} if os.path.exists(f"{rd}/{v}.png") else "MISSING") for v in ("front", "side", "back", "three_quarter")}; imgs["note"] = "PIL missing: size only"
out["images"] = imgs
ok = a["verdict"] == "PASS" and e.get("reimport_ok") and all(isinstance(x, dict) for k, x in imgs.items() if k != "note") and all(x.get("bytes", 0) > 1000 for k, x in imgs.items() if isinstance(x, dict) and k != "note")
out["success"] = bool(ok)
print(json.dumps(out, indent=1, ensure_ascii=False)); json.dump(out, open(f"chair_verify_{client}.json", "w"), indent=1, ensure_ascii=False)
