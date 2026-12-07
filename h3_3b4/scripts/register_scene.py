import sys, json
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/h3_3b/scripts")
import httpx, lab
api = httpx.Client(base_url="http://127.0.0.1:8000", timeout=120, trust_env=False)
base = f"/api/v1/projects/{lab.PROJECT}"
png = "/mnt/c/ai_projects/workstation_ops/h3_3b4/scene_ref/plate_qwen-turbo_42001.png"
ref = lab.check(api.post(f"{base}/references/upload", data={"key": "harbor_scene_plate", "media_type": "IMAGE",
    "notes": "H3-3b4 test_baseline: img-gen qwen-turbo (non-commercial) seed 42001; scene text + visual_style"},
    files={"file": ("harbor_scene_plate.png", open(png, "rb"), "image/png")}), "upload")
lab.check(api.post(f"{base}/references/{lab.dashed(ref['id'])}/lock"), "lock")
current = next(s for s in lab.check(api.get(f"{base}/prompt-registry"), "registry")["scenes"] if s["scene_id"] == "harbor_empty")
body = {k: current[k] for k in ("location", "time_of_day", "lighting", "landmarks", "ambience", "people_policy")}
out = lab.check(api.put(f"{base}/prompt-registry/scenes/harbor_empty_ref", json={**body, "reference_image_id": ref["id"],
    "reference_image_enabled": True, "source_note": "test_baseline (H3-3b4 E3 scene reference)"}), "scene")
print(ref["id"], out["scene_id"], out["reference_image_enabled"])
