"""usage: live_stage2_render.py <clip_index>   (renders exactly one candidate of that clip; hard cap 2 renders for the whole run)"""
import json, sys
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts")
from live_lib import *
import run_closure_render as rcr
cidx = int(sys.argv[1]); st = load(); ep_id = st["episode_id"]
ing = json.load(open(f"{EV}/ingest.json")); c = next(x for x in ing["clips"] if x["clip_index"] == cidx)
cl = rcr.ApiClient(); guard(f"stage2 clip{cidx} start")
renders = rcr.db_renders_count([ep_id]); log(f"renders used so far: {renders}")
if renders >= 2: raise SystemExit("hard render cap (2) reached")
rcr.check_safety(cl); snap = rcr.db_episode_snapshot(ep_id); row = snap[cidx]; clip_id, sc_uuid = row["clip_id"], row["scene_uuid"]
h3_test_flag.arm(180, [clip_id], f"m14_5_qc_gate_clip{cidx}", episode_ids=[ep_id])          # per-clip flag too
desired = "NEW_SCENE_REESTABLISH" if c["workflow_role"] == "START" else "SAME_SCENE_CONTINUATION"
if sc_uuid:
    s = cl.request("GET", f"/story/episodes/{ep_id}/structure")
    cl.request("PATCH", f"/story/scenes/{sc_uuid}", {"expected_revision": s["revision"], "idempotency_key": f"m145-{ep_id[:8]}-{cidx}", "transition": {"execution_transition": desired}})
spec = rcr.build_clip_spec("m14_5", c, sc_uuid, ing["registered_scenes"])
prep = cl.request("POST", "/planning/prepare-candidate", {"clip_id": clip_id, "spec": spec, "seed": 99950 + cidx * 10, "output_prefix": "backend-owned", "latent_prefix": "backend-owned"})
cid = prep["candidate_id"]; det0 = cl.request("GET", f"/review/candidates/{cid}/detail")
meta = (det0.get("workflow_snapshot") or {}).get("metadata") or {}; log(f"clip{cidx} candidate {cid} prepared role={meta.get('workflow_role') or meta.get('workflow_mode')} ctx={det0.get('video_context')}")
guard("prepared")
rcr.wait_queue_idle(cl); cl.request("POST", f"/planning/candidates/{cid}/submit", {}); log("submitted (render started)")
d = rcr.poll_candidate(cl, cid); log(f"render finished status={d['status']}")
st[f"clip{cidx}"] = {"clip_id": clip_id, "candidate_id": cid, "status": d["status"]}; save(st)
guard("render finished")
