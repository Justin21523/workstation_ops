"""Prepare (never submit) the new paths against a DB copy."""
import json, os, shutil, sqlite3, sys, uuid
W = "/mnt/c/ai_projects/workstation_ops/h3_3b4"
D = f"{W}/dry"
os.makedirs(f"{D}/input", exist_ok=True)
for f in ("project.db", "project.db-wal", "project.db-shm"):
    if os.path.exists(f"{D}/{f}"): os.remove(f"{D}/{f}")
src = sqlite3.connect("file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro", uri=True)
dst = sqlite3.connect(f"{D}/project.db"); src.backup(dst)
if not os.path.exists(f"{D}/references"):
    shutil.copytree("/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/references", f"{D}/references")
state = json.load(open("/mnt/c/ai_projects/workstation_ops/h3_3b3/evidence/state_reg.json"))
ep = state["D2_96001"]; eid = ep["episode_id"]; segs = ep["segments"]
c1, c2 = [uuid.UUID(s["clip_id"]).hex for s in segs]
dst.execute("update clips set status='PROMPT_READY', canonical_candidate_id=null where id=?", (c2,))
dst.execute("update episodes set last_canonical_clip_id=?, archived_at=null where id=?", (c1, uuid.UUID(eid).hex))
dst.execute("delete from candidate_speech_windows where candidate_id in (select id from candidates where clip_id=?)", (c2,))
dst.commit(); dst.close()
env = dict(l.split("=", 1) for l in open("/etc/h3-studio/h3-studio.env").read().splitlines() if l.startswith("H3_STUDIO_") and "DISCORD" not in l and "SECRET" not in l)
os.environ.update(env)
os.environ.update(H3_STUDIO_PROJECT_ROOT=D, H3_STUDIO_RENDER_WORKER_ENABLED="false", H3_STUDIO_DISCORD_ENABLED="false", H3_STUDIO_COMFYUI_INPUT_ROOT=os.environ.get("DRY_INPUT") or f"{D}/input")
for k in ("H3_STUDIO_DATABASE_URL",):
    if k in os.environ: os.environ[k] = f"sqlite:///{D}/project.db"
sys.path[:0] = [f"{W}/overlay/src", "/mnt/c/ai_projects/workstation_ops/h3_3b/scripts"]
from fastapi.testclient import TestClient
from h3_studio.main import create_app
import h3_studio, lab
assert h3_studio.__file__.startswith(W)

def snap(cid):
    db = sqlite3.connect(f"{D}/project.db")
    s, q, vc, ac, prompt = db.execute("select workflow_snapshot_json, qc_review_json, video_context, audio_context, final_prompt from candidates where id=?", (uuid.UUID(cid).hex,)).fetchone()
    s, q = json.loads(s), json.loads(q)
    api_ = s["api_prompt"]
    mc = [n["inputs"] for n in api_.values() if n.get("class_type") == "MiniMaxH3MotionContext"]
    ref = [n["inputs"] for n in api_.values() if n.get("class_type") == "MiniMaxH3ReferenceToVideo"][0]
    print("  ctx", vc, ac, [(m["context_length"], m["audio_context_length"]) for m in mc], "frames", q["v31"]["frames"], q["v31"]["compiler_version"], "cut_to", q["v31"]["cut_to"], "env", q["v31"]["environment"])
    print("  refs", sorted(k for k in ref if k.startswith("ref_")))
    return prompt

app = create_app()
with TestClient(app) as api:
    def switch(e, scene="harbor", **o):
        r = api.put(f"/api/v1/episodes/{e}/prompt-compiler", json={"prompt_compiler": "v3", "default_scene_id": scene, "options": {"reference_audio": "profile", **o}})
        assert r.status_code == 200, r.text
    def reject_all():
        db = sqlite3.connect(f"{D}/project.db")
        db.execute("update candidates set status='REJECTED' where clip_id=? and status not in ('APPROVED')", (c2,))
        db.execute("update clips set status='PROMPT_READY' where id=?", (c2,)); db.commit()
    for n, mode in enumerate(("legacy", "short", "start")):
        switch(eid, switch_mode=mode)
        r = lab.prepare(api, segs[1]["clip_id"], segs[1]["spec"], 5000 + n, f"dry4_{mode}")
        print(mode, r.status_code, "" if r.status_code < 300 else r.text[:700])
        if r.status_code < 300:
            p = snap(r.json()["candidate_id"])
            if mode == "start": print(p)
            reject_all()
    png = f"{D}/scene.png"
    os.system(f"ffmpeg -y -v error -f lavfi -i color=c=gray:s=1024x576 -frames:v 1 {png}")
    base = f"/api/v1/projects/{lab.PROJECT}"
    ref = lab.check(api.post(f"{base}/references/upload", data={"key": "dry_scene", "media_type": "IMAGE"}, files={"file": ("scene.png", open(png, "rb"), "image/png")}), "upload")
    lab.check(api.post(f"{base}/references/{lab.dashed(ref['id'])}/lock"), "lock")
    for scene_id, policy in (("dry_empty_ref", "empty"), ("dry_ref", "cast_only")):
        lab.check(api.put(f"{base}/prompt-registry/scenes/{scene_id}", json={**lab.HARBOR, "people_policy": policy, "reference_image_id": ref["id"], "reference_image_enabled": True}), "scene")
    for scene_id, spec in (("dry_empty_ref", lab.spec([], blocking=False, actions="Water moves along the quay.", ending_state="The harbor rests in evening light.")),
                           ("dry_ref", lab.spec([("s2", "I saved this spot just for us.")]))):
        made = lab.new_episode(api, f"dry {scene_id}")
        switch(made["episode_id"], scene_id, empty_style="positive")
        r = lab.prepare(api, made["clip_ids"][0], spec, 5100, f"dry4_{scene_id}")
        print(scene_id, r.status_code, "" if r.status_code < 300 else r.text[:900])
        if r.status_code < 300:
            print(snap(r.json()["candidate_id"]))
