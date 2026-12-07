#!/usr/bin/python3
"""H3-3c-1 Step 2: Real H3 stress test runner (P4, P5, P6, P7) within 85-render cap.

Features:
- Resumable per-(case, seed) state saved in evidence/state_3c1.json
- Hard 85-render budget cap enforced in evidence/render_budget.json
- Uses cumulative h3_test_flag before every episode, clip prepare, and assembly
- Supports --dry-run (DB copy via FastAPI TestClient, 0 GPU) and --live (real H3 + ComfyUI)
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag

API = "http://127.0.0.1:8000/api/v1"
DB_PATH = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
COMFY_OUT = "/mnt/c/ai_tools/comfyui/output"
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c1")
EVID = BASE_DIR / "evidence"
VIDEOS = BASE_DIR / "videos"
PREVIEWS = BASE_DIR / "previews"
BUDGET_FILE = EVID / "render_budget.json"
STATE_FILE = EVID / "state_3c1.json"
LOG_PATH = EVID / "renders_3c1.jsonl"
RENDER_CAP = 85

QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check_system_headroom(min_avail_gib: float = 20.0) -> dict[str, Any]:
    mem_avail_kb = 0
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            mem_avail_kb = int(line.split()[1])
            break
    avail_gib = round(mem_avail_kb / (1024 * 1024), 2)
    dmesg = subprocess.run(["dmesg", "-T"], capture_output=True, text=True, check=False)
    oom_count = sum(1 for ln in dmesg.stdout.splitlines() if "Out of memory" in ln)
    if avail_gib < min_avail_gib:
        raise RuntimeError(f"MemAvailable {avail_gib} GiB < {min_avail_gib} GiB")
    if oom_count > 0:
        raise RuntimeError(f"Kernel OOM detected in dmesg: count={oom_count}")
    return {"mem_available_gib": avail_gib, "oom_count": oom_count}


def load_budget() -> dict[str, Any]:
    EVID.mkdir(parents=True, exist_ok=True)
    if BUDGET_FILE.exists():
        return json.loads(BUDGET_FILE.read_text())
    data = {"cap": RENDER_CAP, "used": 0, "events": []}
    BUDGET_FILE.write_text(json.dumps(data, indent=1))
    return data


def record_render(case_key: str, clip_index: int, candidate_id: str, extra: dict[str, Any] | None = None) -> int:
    b = load_budget()
    b["used"] = int(b["used"]) + 1
    b["events"].append({
        "n": b["used"], "case": case_key, "clip_index": clip_index,
        "candidate_id": candidate_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), **(extra or {}),
    })
    tmp = str(BUDGET_FILE) + ".tmp"
    Path(tmp).write_text(json.dumps(b, indent=1))
    os.replace(tmp, BUDGET_FILE)
    return int(b["used"])


def ensure_budget_available(needed: int = 1) -> None:
    b = load_budget()
    if int(b["used"]) + needed > int(b["cap"]):
        raise RuntimeError(f"Render cap exceeded: used={b['used']} + needed={needed} > cap={b['cap']}")


def count_discord_posted() -> int:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        rows = conn.execute("SELECT delivery_json FROM notification_events").fetchall()
        return sum(1 for (d,) in rows if d and json.loads(d).get("discord_message_id"))
    finally:
        conn.close()


class HttpClient:
    def request(self, method: str, path: str, body: Any = None, timeout: int = 120) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            API + path, data=data, method=method, headers={"Content-Type": "application/json"}
        )
        try:
            with OPENER.open(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {err_body}") from exc


class DryTestClient:
    def __init__(self, client: Any) -> None:
        self.c = client

    def request(self, method: str, path: str, body: Any = None, timeout: int = 120) -> Any:
        r = self.c.request(method, "/api/v1" + path, json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} {method} {path}: {r.text}")
        return r.json() if r.text.strip() else {}


def make_spec(
    *,
    turns: list[tuple[str, str]],
    present: list[str],
    scene_id: str,
    camera: str = "Medium group shot, camera holds steady",
    actions: str = "Characters interact naturally in the scene.",
    audio: str = "Gentle harbor water laps against stone; quiet coastal breeze.",
    blocking: list[dict[str, str]] | None = None,
    shot_plan: str | None = None,
    vocal_events: list[str] | None = None,
    continuity: str = "Continuous framing across the interaction.",
    ending_state: str | None = None,
) -> dict[str, Any]:
    labels = {"s1": "luca", "s2": "alberto", "s3": "marta_test"}
    slots = {"s1": 1, "s2": 2, "s3": 3}
    bindings = []
    char_states = {}
    for idx, k in enumerate(present or ["s1"], 1):
        lbl = labels[k]
        sl = slots[k]
        bindings.append({
            "speaker_key": k, "subject_index": idx, "character_label": lbl,
            "picture_slot_indexes": [sl], "audio_slot_index": sl,
        })
        if present:
            char_states[lbl] = {
                "subject_index": idx, "character_label": lbl,
                "motion_state": "relaxed natural posture",
                "speech_state": "silent at the clip boundary",
                "mouth_state": "closed at the clip boundary",
            }
    ending = ending_state or ("They remain calmly at rest with mouths closed." if present else "The empty scene holds steady in warm light.")
    spec: dict[str, Any] = {
        "purpose": f"H3-3c-1 validation ({scene_id})",
        "story_intent": f"H3-3c-1 validation ({scene_id})",
        "style": "Warm, cinematic, stylized 3D feature-animation look.",
        "continuity": continuity,
        "camera": camera,
        "actions": actions,
        "audio": audio,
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
            "story_state": {"purpose": "H3-3c-1", "expected_ending": ending},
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


# ----------------------------------------------------------------------
# Scenario Definitions: P4, P5, P6, P7
# ----------------------------------------------------------------------
P4_TURNS = [
    ("s2", "Look at that old wooden boat tied right beside the stone pier today."),
    ("s1", "It looks sturdy enough for us to sail all around the bay together."),
    ("s3", "Be careful near the water boys, the wind is getting stronger now."),
    ("s1", "Do not worry Marta, I checked every single rope and oar this morning."),
    ("s1", "We will stay close to the harbor wall and come straight back home."),
    ("s3", "Alright then, just promise me you will listen carefully to the tide."),
]

P4_BLOCKING = [
    [{"speaker_key": "s2", "start": "left", "end": "left"}, {"speaker_key": "s1", "start": "center", "end": "center"}, {"speaker_key": "s3", "start": "right", "end": "right"}],
    [{"speaker_key": "s2", "start": "left", "end": "center"}, {"speaker_key": "s1", "start": "center", "end": "left"}, {"speaker_key": "s3", "start": "right", "end": "right"}],
    [{"speaker_key": "s2", "start": "center", "end": "center"}, {"speaker_key": "s1", "start": "left", "end": "left"}, {"speaker_key": "s3", "start": "right", "end": "right"}],
    [{"speaker_key": "s2", "start": "center", "end": "right"}, {"speaker_key": "s1", "start": "left", "end": "left"}, {"speaker_key": "s3", "start": "right", "end": "center"}],
    [{"speaker_key": "s2", "start": "right", "end": "right"}, {"speaker_key": "s1", "start": "left", "end": "center"}, {"speaker_key": "s3", "start": "center", "end": "left"}],
    [{"speaker_key": "s2", "start": "right", "end": "right"}, {"speaker_key": "s1", "start": "center", "end": "center"}, {"speaker_key": "s3", "start": "left", "end": "left"}],
]

P5_TURNS = [
    ("s1", "Wait, listen to me!"),
    ("s2", "What did you find?"),
    ("s3", "Come inside right now!"),
    ("s1", "Really? Why so fast?"),
    ("s2", "Because supper is ready."),
    ("s3", "Bring the lantern here."),
    ("s1", "Okay, we are coming!"),
]

P6_TURNS = [
    ("s2", "Don't worry, Silenzio, Bruno!"),
    ("s3", "Leave that bicycle alone before supper."),
]
P6_VOCALS = [
    "Alberto lets out a short laugh after",
    "Marta breathes out a sigh",
]


def setup_episode(cl: Any, title: str, scene_id: str, *, auto_reroll: bool = True, live: bool = True) -> dict[str, Any]:
    ep = cl.request("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
        "title": title, "target_runtime_sec": 60,
        "bible": {"title": title, "target_runtime_sec": 60},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    eid = ep["id"]
    if live:
        h3_test_flag.arm(90, episode_ids=[eid], note=f"ep:{title}")
    cl.request("PUT", f"/episodes/{eid}/prompt-compiler", {
        "prompt_compiler": "v3",
        "default_scene_id": scene_id,
        "options": {
            "switch_mode": "short",
            "auto_reroll": auto_reroll,
            "empty_style": "positive",
            "lead_style": "budget",
            "trim_continuation": True,
        },
    })
    st = cl.request("GET", f"/story/episodes/{eid}/structure")
    act_st = cl.request("POST", f"/story/episodes/{eid}/acts", {
        "expected_revision": st["revision"], "idempotency_key": f"act-{eid}",
        "title": "Act 1", "target_runtime_sec": 60,
    })
    act_id = act_st["acts"][0]["id"]
    sc_st = cl.request("POST", f"/story/acts/{act_id}/scenes", {
        "expected_revision": act_st["revision"], "idempotency_key": f"sc1-{eid}",
        "title": scene_id, "location": scene_id, "target_runtime_sec": 60, "estimated_clip_budget": 8,
        "transition": {"execution_transition": "NEW_SCENE_REESTABLISH"},
    })
    sc_id = sc_st["acts"][0]["scenes"][0]["id"]
    bt_st = cl.request("POST", f"/story/scenes/{sc_id}/beats", {
        "expected_revision": sc_st["revision"], "idempotency_key": f"bt1-{eid}",
        "title": "Beat 1", "min_clip_budget": 1, "target_clip_budget": 8, "max_clip_budget": 14,
        "speech_requirement": "OPTIONAL",
    })
    beat_id = bt_st["acts"][0]["scenes"][0]["beats"][0]["id"]
    c1 = cl.request("POST", f"/planning/episodes/{eid}/clips", {"beat_id": beat_id, "purpose": f"{title} clip 1"})
    return {"episode_id": eid, "act_id": act_id, "scene_id": sc_id, "beat_id": beat_id, "clip1_id": c1["id"]}


def set_scene_transition(cl: Any, episode_id: str, scene_id: str, mode: str, tag: str) -> None:
    st = cl.request("GET", f"/story/episodes/{episode_id}/structure")
    cl.request("PATCH", f"/story/scenes/{scene_id}", {
        "expected_revision": st["revision"],
        "idempotency_key": f"tr-{scene_id}-{mode}-{tag}-{st['revision']}",
        "transition": {"execution_transition": mode},
    })


def poll_candidate(cl: Any, cid: str, timeout_s: int = 1200) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        d = cl.request("GET", f"/review/candidates/{cid}/detail")
        if d["status"] in ("REVIEW_PENDING", "FAILED", "APPROVED", "REJECTED"):
            return d
        time.sleep(5)
    raise TimeoutError(f"Candidate {cid} timed out after {timeout_s}s")


def wait_queue_idle(cl: Any, timeout_s: int = 90) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not cl.request("GET", "/pipeline/queue"):
            return
        time.sleep(2)
    raise RuntimeError("Render queue did not drain within timeout")


def run_autoreroll(cid: str) -> dict[str, Any]:
    done = subprocess.run(
        ["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid],
        capture_output=True, text=True, check=True, timeout=1800, env=QC_ENV,
    )
    lines = [ln for ln in done.stdout.strip().splitlines() if ln.strip().startswith("{")]
    return json.loads(lines[-1])


def fetch_speech_window(cid: str) -> dict[str, Any] | None:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        row = db.execute(
            "select speech_in, speech_out, words_json, trim_cut_frames, trim_latent_path "
            "from candidate_speech_windows where candidate_id=?",
            (cid.replace("-", ""),),
        ).fetchone()
        if not row:
            return None
        return {
            "speech_in": row[0], "speech_out": row[1],
            "words": json.loads(row[2] or "[]"),
            "trim_cut_frames": row[3], "trim_latent_path": row[4],
        }
    finally:
        db.close()


def render_clip(cl: Any, case_key: str, episode_id: str, clip_id: str, clip_index: int, spec: dict[str, Any], seed: int, *, live: bool) -> dict[str, Any]:
    if live:
        ensure_budget_available(1)
        wait_queue_idle(cl)
        h3_test_flag.arm(90, [clip_id], f"h3_3c1_{case_key}_c{clip_index}", episode_ids=[episode_id])
    prep = cl.request("POST", "/planning/prepare-candidate", {
        "clip_id": clip_id, "spec": spec, "seed": seed,
        "output_prefix": "backend-owned", "latent_prefix": "backend-owned",
    })
    cid0 = prep["candidate_id"]
    if not live:
        det = cl.request("GET", f"/review/candidates/{cid0}/detail")
        return {
            "candidate_id": cid0, "workflow_profile_id": det["workflow_profile_id"],
            "v31": det["quality_gate"].get("v31"), "prompt": det["prompt"][:160],
        }
    cl.request("POST", f"/planning/candidates/{cid0}/submit", {})
    detail0 = poll_candidate(cl, cid0)
    used_n = record_render(case_key, clip_index, cid0, {"seed": seed, "attempt": 0, "status": detail0["status"]})

    qc = run_autoreroll(cid0)
    final_cid = qc["final_candidate_id"]
    for extra in qc["history"][1:]:
        used_n = record_render(case_key, clip_index, extra["candidate_id"], {
            "attempt": extra["attempt"], "status": extra["status"], "reroll": True,
        })
    print(f"  [{case_key} clip {clip_index}] budget={used_n}/{RENDER_CAP} rerolls={qc['rerolls']} final_fail={qc['history'][-1].get('fail')}", flush=True)
    detail = cl.request("GET", f"/review/candidates/{final_cid}/detail")
    art = (detail.get("output_metadata") or {}).get("video_artifact") or {}
    video_path = str(Path(COMFY_OUT) / (art.get("subfolder") or "") / (art.get("filename") or ""))
    sw = fetch_speech_window(final_cid)
    return {
        "initial_candidate_id": cid0,
        "candidate_id": final_cid,
        "rerolls": qc["rerolls"],
        "history": qc["history"],
        "final_qc": qc["history"][-1],
        "video_path": video_path,
        "speech_window": sw,
        "workflow_profile_id": detail["workflow_profile_id"],
        "v31_mode": (detail["quality_gate"].get("v31") or {}).get("mode"),
        "v31_empty_plate": (detail["quality_gate"].get("v31") or {}).get("empty_plate"),
    }


def approve_candidate(cl: Any, cid: str, *, exit_beat: bool = False) -> None:
    detail = cl.request("GET", f"/review/candidates/{cid}/detail")
    clip_id = detail["clip_id"]
    spec = detail.get("clip_spec") or {}
    turns = spec.get("dialogue_turns") or []
    first_spk = spec.get("first_speaker") or (turns[0].get("speaker_key") if turns else None)
    last_spk = spec.get("last_speaker") or (turns[-1].get("speaker_key") if turns else None)
    if first_spk and last_spk:
        cl.request("PATCH", f"/planning/clips/{clip_id}", {
            "expected_first_speaker": first_spk, "expected_last_speaker": last_spk,
        })
    draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
    checklist = {k: True for k in draft["checklist"]}
    cl.request("POST", f"/review/candidates/{cid}/approve", {
        "actual_ending_state": draft["proposed_actual_ending_state"],
        "actual_first_speaker": draft.get("proposed_first_speaker") or first_spk,
        "actual_last_speaker": draft.get("proposed_last_speaker") or last_spk,
        "checklist": checklist,
        "ending_confirmation": "MATCHES_PLANNED",
        "confirmed_event_ids": [],
        "exit_condition_met": exit_beat,
        "confirmed_memory_deltas": [],
        "confirmed_memory_proposal_ids": [],
    })


def assemble_and_eval(cl: Any, episode_id: str, out_name: str, join_types: list[str]) -> dict[str, Any]:
    h3_test_flag.arm(90, episode_ids=[episode_id], note=f"asm:{out_name}")
    run = cl.request("POST", f"/review/episodes/{episode_id}/assembly/preview", {})
    rid = run["id"]
    for _ in range(120):
        runs = cl.request("GET", f"/review/episodes/{episode_id}/assembly/status")
        cur = next((r for r in runs if r["id"] == rid), None)
        if cur and cur["status"] in ("PASSED", "FAILED"):
            break
        time.sleep(2)
    else:
        raise TimeoutError(f"Assembly {rid} timed out")
    out_path = cur.get("output_path") or ((cur.get("qc_report") or {}).get("output") or {}).get("path")
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    dst = PREVIEWS / f"{out_name}.mp4"
    if out_path and Path(out_path).is_file():
        shutil.copy2(out_path, dst)
    media = (cur.get("qc_report") or {}).get("media") or []
    join_ats, gaps = [], []
    acc = 0.0
    for i, item in enumerate(media):
        t = item.get("trim") or {"start_sec": 0.0, "end_sec": item["duration_sec"]}
        seg_dur = float(t["end_sec"]) - float(t["start_sec"])
        acc += seg_dur
        if i < len(media) - 1:
            join_ats.append(round(acc, 4))
            nxt = media[i + 1]
            nt = nxt.get("trim") or {"start_sec": 0.0, "end_sec": nxt["duration_sec"]}
            a_sp, b_sp = item.get("speech"), nxt.get("speech")
            gap = round((float(t["end_sec"]) - float(a_sp["out"])) + (float(b_sp["in"]) - float(nt["start_sec"])), 4) if a_sp and b_sp else None
            gaps.append({
                "join_index": i + 1,
                "join_type": join_types[i] if i < len(join_types) else "unknown",
                "speaker_change": bool(a_sp and b_sp and a_sp["last"] != b_sp["first"]),
                "gap_sec": gap,
                "at_sec": round(acc, 4),
            })
    join_qc = None
    if dst.is_file() and join_ats:
        cmd = ["/mnt/c/ai_tools/agent/h3-join-qc", "--preview", str(dst), "--project", PROJECT_ID, "--json"]
        for at in join_ats:
            cmd += ["--at", str(at)]
        done = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=600, env=QC_ENV)
        join_qc = json.loads(done.stdout.strip().splitlines()[-1])
        for i, jrow in enumerate(join_qc.get("joins") or []):
            jrow["join_type"] = join_types[i] if i < len(join_types) else "unknown"
    return {
        "assembly_status": cur["status"],
        "preview_path": str(dst) if dst.is_file() else None,
        "media": media,
        "gaps": gaps,
        "join_qc": join_qc,
    }


def archive_episode(cl: Any, episode_id: str) -> None:
    cl.request("POST", f"/studio/episodes/{episode_id}/archive", {})


def run_p4(cl: Any, seed: int, *, live: bool) -> dict[str, Any]:
    ckey = f"P4_{seed}"
    spec = make_spec(
        turns=P4_TURNS, present=["s1", "s2", "s3"], scene_id="harbor_test",
        camera="Medium group shot, camera holds steady on all three characters",
        actions="Luca, Alberto, and Marta stand by the stone quay, shifting positions naturally as they speak.",
    )
    ep = setup_episode(cl, f"H3-3c1 {ckey}", "harbor_test", auto_reroll=True, live=live)
    eid = ep["episode_id"]
    try:
        segs = cl.request("POST", f"/clips/{ep['clip1_id']}/expand-turns", {"spec": spec})["segments"]
        assert len(segs) == 6, f"Expected 6 segments for P4, got {len(segs)}: {[s['speaker_key'] for s in segs]}"
        clips_res, join_types = [], []
        for idx, seg in enumerate(segs, 1):
            if idx == 2:
                set_scene_transition(cl, eid, ep["scene_id"], "SAME_SCENE_CONTINUATION", f"c{idx}")
            seg_spec = copy.deepcopy(seg["spec"])
            seg_spec["blocking"] = P4_BLOCKING[idx - 1]
            r = render_clip(cl, ckey, eid, seg["clip_id"], idx, seg_spec, seed + idx - 1, live=live)
            if live:
                approve_candidate(cl, r["candidate_id"])
                with LOG_PATH.open("a") as lf:
                    lf.write(json.dumps({"case": ckey, "clip_index": idx, **r}) + "\n")
            else:
                r["expected_role"] = seg["workflow_role"]
            if idx > 1:
                join_types.append("same_scene")
            clips_res.append(r)
        asm = assemble_and_eval(cl, eid, ckey, join_types) if live else None
        return {"done": True, "group": "P4", "episode_id": eid, "seed": seed, "clips": clips_res, "assembly": asm}
    finally:
        archive_episode(cl, eid)


def run_p5(cl: Any, seed: int, *, live: bool) -> dict[str, Any]:
    ckey = f"P5_{seed}"
    spec = make_spec(
        turns=P5_TURNS, present=["s1", "s2", "s3"], scene_id="harbor_test",
        camera="Medium group shot, steady framing across all three characters",
        actions="Luca, Alberto, and Marta trade quick exchanges on the sunlit stone pier.",
    )
    ep = setup_episode(cl, f"H3-3c1 {ckey}", "harbor_test", auto_reroll=True, live=live)
    eid = ep["episode_id"]
    try:
        segs = cl.request("POST", f"/clips/{ep['clip1_id']}/expand-turns", {"spec": spec})["segments"]
        assert len(segs) == 7, f"Expected 7 segments for P5, got {len(segs)}"
        clips_res, join_types = [], []
        for idx, seg in enumerate(segs, 1):
            if idx == 2:
                set_scene_transition(cl, eid, ep["scene_id"], "SAME_SCENE_CONTINUATION", f"c{idx}")
            r = render_clip(cl, ckey, eid, seg["clip_id"], idx, seg["spec"], seed + idx - 1, live=live)
            if live:
                approve_candidate(cl, r["candidate_id"])
                with LOG_PATH.open("a") as lf:
                    lf.write(json.dumps({"case": ckey, "clip_index": idx, **r}) + "\n")
            if idx > 1:
                join_types.append("same_scene")
            clips_res.append(r)
        asm = assemble_and_eval(cl, eid, ckey, join_types) if live else None
        return {"done": True, "group": "P5", "episode_id": eid, "seed": seed, "clips": clips_res, "assembly": asm}
    finally:
        archive_episode(cl, eid)


def run_p6(cl: Any, seed: int, *, live: bool) -> dict[str, Any]:
    ckey = f"P6_{seed}"
    spec = make_spec(
        turns=P6_TURNS, present=["s1", "s2", "s3"], scene_id="harbor_test",
        camera="Medium group shot, steady framing",
        actions="Alberto smiles warmly while teasing Luca as Marta watches from the side.",
        vocal_events=P6_VOCALS,
    )
    ep = setup_episode(cl, f"H3-3c1 {ckey}", "harbor_test", auto_reroll=True, live=live)
    eid = ep["episode_id"]
    try:
        segs = cl.request("POST", f"/clips/{ep['clip1_id']}/expand-turns", {"spec": spec})["segments"]
        assert len(segs) == 2, f"Expected 2 segments for P6, got {len(segs)}"
        clips_res, join_types = [], []
        for idx, seg in enumerate(segs, 1):
            if idx == 2:
                set_scene_transition(cl, eid, ep["scene_id"], "SAME_SCENE_CONTINUATION", f"c{idx}")
            r = render_clip(cl, ckey, eid, seg["clip_id"], idx, seg["spec"], seed + idx - 1, live=live)
            if live:
                approve_candidate(cl, r["candidate_id"])
                with LOG_PATH.open("a") as lf:
                    lf.write(json.dumps({"case": ckey, "clip_index": idx, **r}) + "\n")
            if idx > 1:
                join_types.append("same_scene")
            clips_res.append(r)
        asm = assemble_and_eval(cl, eid, ckey, join_types) if live else None
        return {"done": True, "group": "P6", "episode_id": eid, "seed": seed, "clips": clips_res, "assembly": asm}
    finally:
        archive_episode(cl, eid)


def _add_scene_beat_clip(cl: Any, eid: str, act_id: str, seq_label: str, scene_id: str, clip_purpose: str, *, transition: str = "NEW_SCENE_REESTABLISH", max_budget: int = 4) -> tuple[str, str, str]:
    st = cl.request("GET", f"/story/episodes/{eid}/structure")
    sc_st = cl.request("POST", f"/story/acts/{act_id}/scenes", {
        "expected_revision": st["revision"], "idempotency_key": f"sc-{seq_label}-{eid}",
        "title": f"{scene_id}-{seq_label}", "location": scene_id, "target_runtime_sec": 30, "estimated_clip_budget": max_budget,
        "transition": {"execution_transition": transition},
    })
    sc_id = sc_st["acts"][0]["scenes"][-1]["id"]
    bt_st = cl.request("POST", f"/story/scenes/{sc_id}/beats", {
        "expected_revision": sc_st["revision"], "idempotency_key": f"bt-{seq_label}-{eid}",
        "title": f"Beat {seq_label}", "min_clip_budget": 1, "target_clip_budget": max_budget, "max_clip_budget": max_budget,
        "speech_requirement": "OPTIONAL",
    })
    bt_id = bt_st["acts"][0]["scenes"][-1]["beats"][0]["id"]
    c = cl.request("POST", f"/planning/episodes/{eid}/clips", {"beat_id": bt_id, "purpose": clip_purpose})
    return sc_id, bt_id, c["id"]


def run_p7(cl: Any, seed: int, *, live: bool) -> dict[str, Any]:
    """5-clip cross-scene, empty-plate, START, cut (2->3), continuation sequence."""
    ckey = f"P7_{seed}"
    ep = setup_episode(cl, f"H3-3c1 {ckey}", "harbor_test", auto_reroll=True, live=live)
    eid, act_id = ep["episode_id"], ep["act_id"]
    try:
        clips_res = []
        # Clip 1: harbor_test daytime 2-cast dialogue + slow push-in + turn
        s1 = make_spec(
            turns=[("s1", "Come on Alberto, let us head up the pier path now.")],
            present=["s1", "s2"], scene_id="harbor_test",
            camera="Medium two-shot with slow push-in",
            actions="Luca turns slightly toward the stone steps while speaking to Alberto.",
            audio="Soft harbor water and gentle coastal breeze.",
            blocking=[{"speaker_key": "s1", "start": "left", "end": "left"}, {"speaker_key": "s2", "start": "right", "end": "right"}],
        )
        r1 = render_clip(cl, ckey, eid, ep["clip1_id"], 1, s1, seed, live=live)
        if live:
            approve_candidate(cl, r1["candidate_id"], exit_beat=True)
            with LOG_PATH.open("a") as lf:
                lf.write(json.dumps({"case": ckey, "clip_index": 1, **r1}) + "\n")
        clips_res.append(r1)

        # Clip 2: cut to kitchen_night_test empty plate (h3_empty_fl2va_i2v + 53104)
        _, _, cid2_slot = _add_scene_beat_clip(cl, eid, act_id, "s2empty", "kitchen_night_test", "Kitchen empty plate", max_budget=1)
        s2 = make_spec(
            turns=[], present=[], scene_id="kitchen_night_test",
            camera="Wide establishing shot holds steady across the warm kitchen",
            actions="Warm hanging lamp light glows over the rustic table and copper pans.",
            audio="Quiet rustic kitchen interior with soft evening crickets outside the window.",
            continuity="New night scene establishing the kitchen.",
            ending_state="The empty kitchen table holds steady in warm lamp light.",
        )
        r2 = render_clip(cl, ckey, eid, cid2_slot, 2, s2, seed + 1, live=live)
        if live:
            approve_candidate(cl, r2["candidate_id"], exit_beat=True)
            with LOG_PATH.open("a") as lf:
                lf.write(json.dumps({"case": ckey, "clip_index": 2, **r2}) + "\n")
        clips_res.append(r2)

        # Clip 3: kitchen_night_test START (Luca + Marta at table)
        _, _, cid3_slot = _add_scene_beat_clip(cl, eid, act_id, "s3start", "kitchen_night_test", "Kitchen table Luca Marta", max_budget=1)
        s3 = make_spec(
            turns=[("s3", "Sit down beside the wooden table, dinner is warm.")],
            present=["s1", "s3"], scene_id="kitchen_night_test",
            camera="Medium two-shot at the kitchen table, camera holds steady",
            actions="Marta stands beside the rustic table facing Luca warmly.",
            audio="Quiet warm kitchen interior with subtle faint night wind outside.",
            blocking=[{"speaker_key": "s1", "start": "left", "end": "left"}, {"speaker_key": "s3", "start": "right", "end": "right"}],
        )
        r3 = render_clip(cl, ckey, eid, cid3_slot, 3, s3, seed + 2, live=live)
        if live:
            approve_candidate(cl, r3["candidate_id"], exit_beat=True)
            with LOG_PATH.open("a") as lf:
                lf.write(json.dumps({"case": ckey, "clip_index": 3, **r3}) + "\n")
        clips_res.append(r3)

        # Clips 4 & 5: Scene 4 NEW_SCENE_REESTABLISH with expand-turns (Alberto cut in 2->3 + continuation)
        sc4_id, _, cid4_slot = _add_scene_beat_clip(cl, eid, act_id, "s4cut3", "kitchen_night_test", "Cut to 3-cast and end", max_budget=4)
        s45 = make_spec(
            turns=[
                ("s2", "Wait for me, I smelled that warm bread from outside!"),
                ("s1", "Pull up a wooden chair beside us, there is plenty left."),
            ],
            present=["s1", "s2", "s3"], scene_id="kitchen_night_test",
            camera="Medium group shot with subtle pan framing all three characters",
            actions="Alberto steps cleanly up to the table joining Luca and Marta.",
            audio="Quiet warm kitchen interior with soft rustic table ambience.",
            blocking=[
                {"speaker_key": "s1", "start": "left", "end": "left"},
                {"speaker_key": "s2", "start": "center", "end": "center"},
                {"speaker_key": "s3", "start": "right", "end": "right"},
            ],
        )
        segs45 = cl.request("POST", f"/clips/{cid4_slot}/expand-turns", {"spec": s45})["segments"]
        assert len(segs45) == 2, f"Expected 2 segments for P7 4+5, got {len(segs45)}"
        for j_idx, seg in enumerate(segs45, 4):
            if j_idx == 5:
                set_scene_transition(cl, eid, sc4_id, "SAME_SCENE_CONTINUATION", "c5")
            seg_spec = copy.deepcopy(seg["spec"])
            if j_idx == 4:
                seg_spec["shot_plan"] = "cut"
            r45 = render_clip(cl, ckey, eid, seg["clip_id"], j_idx, seg_spec, seed + j_idx - 1, live=live)
            if live:
                approve_candidate(cl, r45["candidate_id"], exit_beat=(j_idx == 5))
                with LOG_PATH.open("a") as lf:
                    lf.write(json.dumps({"case": ckey, "clip_index": j_idx, **r45}) + "\n")
            clips_res.append(r45)

        join_types = ["scene_cut", "scene_cut", "scene_cut", "same_scene"]
        asm = assemble_and_eval(cl, eid, ckey, join_types) if live else None
        return {"done": True, "group": "P7", "episode_id": eid, "seed": seed, "clips": clips_res, "assembly": asm}
    finally:
        archive_episode(cl, eid)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--only", help="Comma-separated groups e.g. P4,P5,P6,P7")
    args = ap.parse_args()
    if args.dry_run == args.live:
        ap.error("Specify exactly one of --dry-run or --live")

    groups = args.only.split(",") if args.only else ["P4", "P5", "P6", "P7"]
    runners = {"P4": run_p4, "P5": run_p5, "P6": run_p6, "P7": run_p7}

    if args.dry_run:
        with tempfile.TemporaryDirectory(prefix="h3_3c1_plan_dry_") as tmp:
            tmp_db = os.path.join(tmp, "project.db")
            subprocess.run(["sqlite3", DB_PATH, f".backup {tmp_db}"], check=True)
            os.environ["H3_STUDIO_DATABASE_URL"] = f"sqlite:///{tmp_db}"
            os.environ["H3_STUDIO_PROJECT_ROOT"] = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project"
            os.environ["H3_STUDIO_COMFYUI_INPUT_ROOT"] = "/mnt/c/ai_tools/comfyui/input"
            os.environ["H3_STUDIO_FFPROBE_PATH"] = shutil.which("ffprobe") or "ffprobe"
            os.environ["H3_STUDIO_COMFYUI_AUTO_START"] = "false"
            sys.path.insert(0, "/mnt/c/ai_projects/minimax-h3-comfyui/backend/src")
            from fastapi.testclient import TestClient
            from h3_studio.main import create_app
            summary = {}
            with TestClient(create_app()) as tc:
                cl = DryTestClient(tc)
                for g in groups:
                    summary[g] = runners[g](cl, 99401, live=False)
            (EVID / "dry_run_p4_p7.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
            for g, res in summary.items():
                print(g, "clips:", len(res["clips"]), "modes:", [c.get("v31", {}).get("mode") for c in res["clips"]],
                      "empty:", [c.get("v31", {}).get("empty_plate") for c in res["clips"]],
                      "expected_roles:", [c.get("expected_role") for c in res["clips"]])
        return 0

    hr = check_system_headroom()
    discord_before = count_discord_posted()
    print(f"Live start | headroom={hr} | budget={load_budget()['used']}/{RENDER_CAP} | discord_posted={discord_before}", flush=True)
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    cl = HttpClient()
    try:
        for g in groups:
            for s_idx, seed in enumerate((99401, 99501), 1):
                ckey = f"{g}_{seed}"
                if state.get(ckey, {}).get("done"):
                    print(f"Skipping completed {ckey}", flush=True)
                    continue
                check_system_headroom()
                print(f"=== Running {ckey} ===", flush=True)
                state[ckey] = runners[g](cl, seed, live=True)
                STATE_FILE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
    finally:
        h3_test_flag.disarm(10)
    discord_after = count_discord_posted()
    print(f"Live complete | budget={load_budget()['used']}/{RENDER_CAP} | discord_delta={discord_after - discord_before}", flush=True)
    if discord_after != discord_before:
        raise RuntimeError(f"Discord leaked {discord_after - discord_before} messages!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
