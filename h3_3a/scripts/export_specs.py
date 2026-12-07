#!/usr/bin/env python3
"""Read-only export of the latest candidate per clip (ClipSpec + mode + planned frames + roster) into test fixtures."""
import json
import sqlite3

DB = "file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro"
OUT = "/mnt/c/ai_projects/workstation_ops/h3_3a/compiler_v3/tests/fixtures_specs.json"
db = sqlite3.connect(DB, uri=True)
rows = db.execute("""select e.title, e.episode_number, cl.clip_index, cl.id, ca.id, ca.candidate_number, ca.clip_spec_json, ca.workflow_snapshot_json
    from clips cl join episodes e on e.id=cl.episode_id join candidates ca on ca.clip_id=cl.id
    and ca.candidate_number=(select max(candidate_number) from candidates where clip_id=cl.id) order by e.title, e.episode_number, cl.clip_index""").fetchall()
out = []
for title, ep, idx, clip, cand, number, spec, snap in rows:
    spec, ap = json.loads(spec), json.loads(snap or "{}").get("api_prompt") or {}
    mode = "CONTINUE" if any(n["class_type"] == "MiniMaxH3MotionContext" for n in ap.values()) else ("START" if ap else None)
    if mode is None:                                   # never submitted: derive from the clip position
        mode = "START" if idx == 1 else "CONTINUE"
    seconds = next((n["inputs"]["value"] for n in ap.values() if n["class_type"] == "PrimitiveFloat"), 5)
    out.append({"episode_title": title, "episode": ep, "clip_index": idx, "clip_id": clip, "candidate_id": cand, "candidate_number": number,
                "mode": mode, "planned_frames": max(5, round(seconds * 24)) + (5 - max(5, round(seconds * 24)) % 17) % 17,
                "spec": spec})
json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
print(len(out), "clips;", sum(1 for x in out if x["spec"].get("dialogue_turns")), "with dialogue")
