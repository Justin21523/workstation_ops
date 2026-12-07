#!/usr/bin/env python3
"""usage: render_png.py <api_workflow.json> <out.png> — submit to ComfyUI 8188, wait, download first output image."""
import json, sys, time, urllib.request, urllib.parse, hashlib
C = "http://127.0.0.1:8188"
wf = json.load(open(sys.argv[1]))
req = urllib.request.Request(f"{C}/prompt", data=json.dumps({"prompt": wf, "client_id": "m40"}).encode(), headers={"Content-Type": "application/json"})
pid = json.loads(urllib.request.urlopen(req).read())["prompt_id"]
t0 = time.time()
while True:
    h = json.loads(urllib.request.urlopen(f"{C}/history/{pid}").read())
    if pid in h and h[pid].get("status", {}).get("completed") is not None:
        break
    if time.time() - t0 > 900: sys.exit("timeout")
    time.sleep(1)
st = h[pid]["status"]
img = [i for o in h[pid]["outputs"].values() for i in o.get("images", [])][0]
data = urllib.request.urlopen(f"{C}/view?" + urllib.parse.urlencode({"filename": img["filename"], "subfolder": img["subfolder"], "type": img["type"]})).read()
open(sys.argv[2], "wb").write(data)
print(json.dumps({"prompt_id": pid, "status": st.get("status_str"), "wall_s": round(time.time() - t0, 1), "comfy_file": img["filename"], "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}))
