#!/usr/bin/env python3
"""H3-3c-1 Step 1: 0-render dry-run preflight on a temp copy of project.db via FastAPI TestClient."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

SRC_DB = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
REPO_BACKEND = "/mnt/c/ai_projects/minimax-h3-comfyui/backend"
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"

sys.path.insert(0, os.path.join(REPO_BACKEND, "src"))


def make_spec(
    *,
    turns: list[tuple[str, str]],
    present: list[str],
    scene_id: str,
    camera: str = "Medium group shot, camera holds steady",
    actions: str = "They talk naturally in the scene.",
    blocking: list[dict] | None = None,
    shot_plan: str | None = None,
    vocal_events: list[str] | None = None,
    continuity: str = "Continuous scene check.",
    ending_state: str | None = None,
) -> dict:
    labels = {"s1": "luca", "s2": "alberto", "s3": "marta_test"}
    bindings = []
    char_states = {}
    for idx, k in enumerate(present or ["s1"], 1):
        lbl = labels[k]
        slot = {"s1": 1, "s2": 2, "s3": 3}[k]
        bindings.append({
            "speaker_key": k,
            "subject_index": idx,
            "character_label": lbl,
            "picture_slot_indexes": [slot],
            "audio_slot_index": slot,
        })
        if present:
            char_states[lbl] = {
                "subject_index": idx,
                "character_label": lbl,
                "motion_state": "natural calm pose",
                "speech_state": "silent at the clip boundary",
                "mouth_state": "closed at the clip boundary",
            }
    ending = ending_state or ("They remain calmly at rest, mouths closed." if present else "The empty location holds steady.")
    spec = {
        "purpose": "H3-3c-1 dry-run preflight check",
        "story_intent": "H3-3c-1 dry-run preflight check",
        "style": "Warm, cinematic, stylized 3D feature-animation look.",
        "continuity": continuity,
        "camera": camera,
        "actions": actions,
        "audio": "Soft harbor water and gentle breeze.",
        "ending_state": ending,
        "planned_ending_state": {
            "description": ending,
            "character_states": char_states,
            "environment_state": {
                "scene_continuity_mode": "SAME_SCENE" if present else "NEW_SCENE_REESTABLISH",
                "source": "SCENE_BEAT_AUTHORITY",
                "future_arc_excluded_from_current_prompt": True,
            },
            "camera_state": {"description": ending},
            "story_state": {"purpose": "H3-3c-1 dry-run", "expected_ending": ending},
            "continuity_notes": continuity,
            "speaker_boundary": {
                "first_speaker": turns[0][0] if turns else None,
                "last_speaker": turns[-1][0] if turns else None,
                "active_speaker_at_boundary": None,
                "silent_tail_seconds": 0.6 if turns else 0.0,
                "all_mouths_closed_at_boundary": True,
            },
        },
        "bindings": bindings,
        "present_subject_keys": present,
        "dialogue_turns": [{"order": i, "speaker_key": k, "text": t} for i, (k, t) in enumerate(turns, 1)],
        "intentional_vocal_events": vocal_events or [],
        "clip_mode": "ACTION",
        "first_speaker": turns[0][0] if turns else None,
        "last_speaker": turns[-1][0] if turns else None,
        "silent_tail_seconds": 0.6 if turns else 0.0,
        "scene_id": scene_id,
    }
    if blocking:
        spec["blocking"] = blocking
    if shot_plan:
        spec["shot_plan"] = shot_plan
    return spec


def create_episode(client, title: str, scene_id: str, switch_mode: str = "short") -> dict:
    r = client.post(f"/api/v1/studio/projects/{PROJECT_ID}/episodes", json={
        "title": title, "target_runtime_sec": 60,
        "bible": {"title": title, "target_runtime_sec": 60},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    assert r.status_code in (200, 201), r.text
    eid = r.json()["id"]
    r2 = client.put(f"/api/v1/episodes/{eid}/prompt-compiler", json={
        "prompt_compiler": "v3",
        "default_scene_id": scene_id,
        "options": {"switch_mode": switch_mode, "auto_reroll": True, "empty_style": "positive", "lead_style": "budget", "trim_continuation": True},
    })
    assert r2.status_code == 200, r2.text
    rev = client.get(f"/api/v1/story/episodes/{eid}/structure").json()["revision"]
    act = client.post(f"/api/v1/story/episodes/{eid}/acts", json={"expected_revision": rev, "idempotency_key": f"a-{eid}", "title": "Act 1", "target_runtime_sec": 60}).json()
    aid = act["acts"][0]["id"]
    sc = client.post(f"/api/v1/story/acts/{aid}/scenes", json={"expected_revision": act["revision"], "idempotency_key": f"s-{eid}", "title": "Scene 1", "location": scene_id, "target_runtime_sec": 60, "estimated_clip_budget": 6, "transition": {"execution_transition": "NEW_SCENE_REESTABLISH"}}).json()
    sid = sc["acts"][0]["scenes"][0]["id"]
    bt = client.post(f"/api/v1/story/scenes/{sid}/beats", json={"expected_revision": sc["revision"], "idempotency_key": f"b-{eid}", "title": "Beat 1", "min_clip_budget": 1, "target_clip_budget": 6, "max_clip_budget": 12, "speech_requirement": "OPTIONAL"}).json()
    bid = bt["acts"][0]["scenes"][0]["beats"][0]["id"]
    c1 = client.post(f"/api/v1/planning/episodes/{eid}/clips", json={"beat_id": bid, "purpose": title}).json()
    return {"episode_id": eid, "scene_id": sid, "beat_id": bid, "clip1_id": c1["id"]}


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="h3_3c1_dryrun_") as tmp:
        tmp_db = os.path.join(tmp, "project.db")
        subprocess.run(["sqlite3", SRC_DB, f".backup {tmp_db}"], check=True)
        os.environ["H3_STUDIO_DATABASE_URL"] = f"sqlite:///{tmp_db}"
        os.environ["H3_STUDIO_PROJECT_ROOT"] = os.path.join(REPO_BACKEND, "var", "dev-project")
        os.environ["H3_STUDIO_COMFYUI_INPUT_ROOT"] = "/mnt/c/ai_tools/comfyui/input"
        os.environ["H3_STUDIO_FFPROBE_PATH"] = shutil.which("ffprobe") or "ffprobe"
        os.environ["H3_STUDIO_COMFYUI_AUTO_START"] = "false"

        from fastapi.testclient import TestClient
        from h3_studio.main import create_app

        app = create_app()
        out = {}
        with TestClient(app) as client:
            # Case 1: 3 characters simultaneously in frame, s3 speaking
            try:
                ep1 = create_episode(client, "DryRun 1: 3-cast", "harbor_test")
                spec1 = make_spec(
                    turns=[("s3", "Good morning boys, come inside before the breeze gets chilly.")],
                    present=["s1", "s2", "s3"],
                    scene_id="harbor_test",
                    blocking=[
                        {"speaker_key": "s1", "start": "left", "end": "left"},
                        {"speaker_key": "s2", "start": "center", "end": "center"},
                        {"speaker_key": "s3", "start": "right", "end": "right"},
                    ],
                )
                r = client.post("/api/v1/planning/prepare-candidate", json={"clip_id": ep1["clip1_id"], "spec": spec1, "seed": 61001, "output_prefix": "backend-owned", "latent_prefix": "backend-owned"})
                if r.status_code != 202:
                    out["case1_3cast"] = {"ok": False, "status": r.status_code, "error": r.text}
                else:
                    cid = r.json()["candidate_id"]
                    det = client.get(f"/api/v1/review/candidates/{cid}/detail").json()
                    wf = det.get("workflow_snapshot") or {}
                    h3_inputs = {}
                    prompt_txt = ""
                    for nid, node in (wf.get("api_prompt") or wf).items():
                        if isinstance(node, dict) and node.get("class_type") == "MiniMaxH3ReferenceToVideo":
                            h3_inputs = node.get("inputs") or {}
                        if isinstance(node, dict) and node.get("class_type") == "PrimitiveStringMultiline":
                            prompt_txt = (node.get("inputs") or {}).get("value", "")
                    flat_refs = {k: v for k, v in h3_inputs.items() if k.startswith(("ref_images.", "ref_audios."))}
                    out["case1_3cast"] = {"ok": True, "flat_refs": flat_refs, "bindings": (det.get("quality_gate") or {}).get("v31", {}).get("bindings"), "prompt_has_s3": "<Picture 3>" in prompt_txt}
            except Exception as e:
                out["case1_3cast"] = {"ok": False, "exc": traceback.format_exc()}

            # Case 2: scene switch harbor_test -> kitchen_night_test (empty fl2va plate -> START kitchen)
            try:
                ep2 = create_episode(client, "DryRun 2: scene switch", "harbor_test")
                spec2_empty = make_spec(
                    turns=[],
                    present=[],
                    scene_id="kitchen_night_test",
                    camera="Wide establishing shot of the quiet kitchen",
                    actions="Soft moonlight filters through the window onto empty kitchen surfaces.",
                    continuity="New scene at kitchen_night_test.",
                )
                r = client.post("/api/v1/planning/prepare-candidate", json={"clip_id": ep2["clip1_id"], "spec": spec2_empty, "seed": 61002, "output_prefix": "backend-owned", "latent_prefix": "backend-owned"})
                if r.status_code != 202:
                    out["case2_empty_kitchen"] = {"ok": False, "status": r.status_code, "error": r.text}
                else:
                    cid = r.json()["candidate_id"]
                    det = client.get(f"/api/v1/review/candidates/{cid}/detail").json()
                    wf_snap = det.get("workflow_snapshot") or {}
                    api_e = wf_snap.get("api_prompt") or wf_snap
                    h3_i2v = [n.get("inputs") for n in api_e.values() if isinstance(n, dict) and n.get("class_type") == "MiniMaxH3ImageToVideo"]
                    load_imgs = [n.get("inputs", {}).get("image") for n in api_e.values() if isinstance(n, dict) and n.get("class_type") == "LoadImage"]
                    out["case2_empty_kitchen"] = {
                        "ok": True,
                        "workflow_profile_id": det.get("workflow_profile_id"),
                        "v31_empty_plate": (det.get("quality_gate") or {}).get("v31", {}).get("empty_plate"),
                        "h3_empty_fl2va_i2v": len(h3_i2v) == 1,
                        "first_frame_53104": any("kitchen_night_plate_53104" in str(x) for x in load_imgs),
                    }
            except Exception as e:
                out["case2_empty_kitchen"] = {"ok": False, "exc": traceback.format_exc()}

            # Case 3: camera movement + shot_plan="cut" in single clip spec (and turn expansion)
            try:
                ep3 = create_episode(client, "DryRun 3: camera & cut", "harbor_test")
                spec3 = make_spec(
                    turns=[("s1", "Let us check the harbor path before sunset."), ("s2", "Right behind you, let us move closer.")],
                    present=["s1", "s2"],
                    scene_id="harbor_test",
                    camera="Medium two-shot with slow push-in, subtle pan left",
                    shot_plan="cut",
                )
                exp = client.post(f"/api/v1/planning/clips/{ep3['clip1_id']}/expand", json={"spec": spec3}) if False else None
                from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
                # Direct prepare + inspect prompt for single camera move vs expand_spec
                from h3_studio.planning.h3_prompt_v3.turns import expand_spec
                segs = expand_spec(spec3, [{"speaker_key": "s1", "name": "Luca"}, {"speaker_key": "s2", "name": "Alberto"}], "short")
                # Also compile Clip 1 directly with cut & dual camera movement ("slow push-in, subtle pan")
                spec3_single = make_spec(
                    turns=[("s1", "Let us check the harbor path before supper.")],
                    present=["s1", "s2"],
                    scene_id="harbor_test",
                    camera="Medium two-shot with slow push-in, subtle pan",
                    shot_plan="cut",
                )
                r = client.post("/api/v1/planning/prepare-candidate", json={"clip_id": ep3["clip1_id"], "spec": spec3_single, "seed": 61003, "output_prefix": "backend-owned", "latent_prefix": "backend-owned"})
                prompt_cam = ""
                if r.status_code == 202:
                    det = client.get(f"/api/v1/review/candidates/{r.json()['candidate_id']}/detail").json()
                    wf = det.get("workflow_snapshot") or {}
                    for node in (wf.get("api_prompt") or wf).values():
                        if isinstance(node, dict) and node.get("class_type") == "PrimitiveStringMultiline":
                            prompt_cam = (node.get("inputs") or {}).get("value", "")
                out["case3_camera_cut"] = {
                    "ok": r.status_code == 202,
                    "status": r.status_code,
                    "expand_roles": [s["role"] for s in segs],
                    "expand_shot_plan_preserved": [s["spec"].get("shot_plan") for s in segs],
                    "push_in_in_prompt": "pushes in with small amplitude at slow speed" in prompt_cam,
                    "subtle_pan_in_prompt": "pans at slow speed" in prompt_cam,
                    "cut_in_prompt": "cuts cleanly into this framing" in prompt_cam,
                    "camera_line": [ln for ln in prompt_cam.splitlines() if "The camera " in ln],
                    "error": None if r.status_code == 202 else r.text,
                }
            except Exception:
                out["case3_camera_cut"] = {"ok": False, "exc": traceback.format_exc()}

            # Case 4: vocal event + foreign phrase "Silenzio, Bruno!" + h3-dialogue-qc align check
            try:
                ep4 = create_episode(client, "DryRun 4: vocal + Silenzio", "harbor_test")
                spec4 = make_spec(
                    turns=[("s2", "Don't worry, Silenzio, Bruno!")],
                    present=["s1", "s2"],
                    scene_id="harbor_test",
                    vocal_events=["Alberto lets out a short laugh after"],
                )
                r = client.post("/api/v1/planning/prepare-candidate", json={"clip_id": ep4["clip1_id"], "spec": spec4, "seed": 61004, "output_prefix": "backend-owned", "latent_prefix": "backend-owned"})
                prompt4 = ""
                if r.status_code == 202:
                    det = client.get(f"/api/v1/review/candidates/{r.json()['candidate_id']}/detail").json()
                    wf = det.get("workflow_snapshot") or {}
                    for node in (wf.get("api_prompt") or wf).values():
                        if isinstance(node, dict) and node.get("class_type") == "PrimitiveStringMultiline":
                            prompt4 = (node.get("inputs") or {}).get("value", "")
                sys.path.insert(0, "/mnt/c/ai_tools/agent")
                import dlg_align
                edge_exact = dlg_align.edges("Don't worry, Silenzio, Bruno!", ["Don't", "worry,", "Silenzio,", "Bruno!"])
                edge_silencio = dlg_align.edges("Don't worry, Silenzio, Bruno!", ["Don't", "worry,", "Silencio", "Bruno!"])
                out["case4_vocal_foreign"] = {
                    "ok": r.status_code == 202,
                    "status": r.status_code,
                    "vocal_in_prompt": "wordless laugh" in prompt4,
                    "foreign_in_prompt": "Silenzio, Bruno!" in prompt4,
                    "edge_exact": edge_exact,
                    "edge_silencio": edge_silencio,
                    "error": None if r.status_code == 202 else r.text,
                }
            except Exception:
                out["case4_vocal_foreign"] = {"ok": False, "exc": traceback.format_exc()}

        print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
