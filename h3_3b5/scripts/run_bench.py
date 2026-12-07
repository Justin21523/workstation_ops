#!/usr/bin/python3
"""H3-3b5 benchmark & regression runner (Step 3 A2, Step 4 B2 H3, Step 5 C).

Enforces global 100-render cap via evidence/render_budget.json, arms h3_test_flag,
runs CPU-only QC (CUDA_VISIBLE_DEVICES=""), checks memory headroom, and archives every test episode.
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

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3b5")
EVID = BASE_DIR / "evidence"
VIDEOS = BASE_DIR / "videos"
PREVIEWS = BASE_DIR / "previews"
BUDGET_FILE = EVID / "render_budget.json"
RENDER_CAP = 100

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}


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


def record_render(phase: str, case_key: str, clip_index: int, candidate_id: str, extra: dict[str, Any] | None = None) -> int:
    b = load_budget()
    b["used"] = int(b["used"]) + 1
    b["events"].append({
        "n": b["used"], "phase": phase, "case": case_key, "clip_index": clip_index,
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


def api(method: str, path: str, body: Any = None, timeout: int = 120) -> Any:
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


def base_spec(
    *,
    turns: list[tuple[str, str]],
    scene_id: str = "harbor",
    camera: str = "Medium two-shot, camera holds steady on both characters",
    actions: str = "They stand side by side at the harbor rail, speaking naturally.",
    present: list[str] | None = None,
) -> dict[str, Any]:
    if present is None:
        present = ["s1", "s2"]
    bindings = []
    if "s1" in present or not present:
        bindings.append({
            "speaker_key": "s1", "subject_index": 1, "character_label": "luca",
            "picture_slot_indexes": [1], "audio_slot_index": 1,
        })
    if "s2" in present:
        bindings.append({
            "speaker_key": "s2", "subject_index": 2 if "s1" in present else 1, "character_label": "alberto",
            "picture_slot_indexes": [2], "audio_slot_index": 2,
        })
    char_states = {}
    if "s1" in present:
        char_states["luca"] = {
            "subject_index": 1, "character_label": "luca",
            "motion_state": "as described by the validated ClipSpec",
            "speech_state": "silent at the clip boundary", "mouth_state": "closed at the clip boundary",
        }
    if "s2" in present:
        char_states["alberto"] = {
            "subject_index": 2 if "s1" in present else 1, "character_label": "alberto",
            "motion_state": "as described by the validated ClipSpec",
            "speech_state": "silent at the clip boundary", "mouth_state": "closed at the clip boundary",
        }
    dialogue_turns = [{"order": i, "speaker_key": k, "text": t} for i, (k, t) in enumerate(turns, 1)]
    first_spk = turns[0][0] if turns else None
    last_spk = turns[-1][0] if turns else None
    ending = "They remain at the harbor rail, mouths closed." if present else "The empty harbor holds steady in warm golden sunlight."
    return {
        "purpose": "H3-3b5 verification of the harbor exchange",
        "story_intent": "H3-3b5 verification of the harbor exchange",
        "style": "Warm, cinematic, high-fidelity stylized 3D feature-animation look.",
        "continuity": "Establishing two-shot, harbor setting." if present else "Empty harbor establishing shot.",
        "camera": camera,
        "actions": actions,
        "audio": "Gentle harbor water laps against the stone quay. A light sea breeze moves gently across the quiet water.",
        "ending_state": ending,
        "planned_ending_state": {
            "description": ending,
            "character_states": char_states,
            "environment_state": {
                "scene_continuity_mode": "SAME_SCENE",
                "source": "SCENE_BEAT_AUTHORITY",
                "future_arc_excluded_from_current_prompt": True,
            },
            "camera_state": {"description": ending},
            "story_state": {"purpose": "H3-3b5 verification", "expected_ending": ending},
            "continuity_notes": "H3-3b5 continuity check.",
            "speaker_boundary": {
                "first_speaker": first_spk,
                "last_speaker": last_spk,
                "active_speaker_at_boundary": None,
                "silent_tail_seconds": 0.6 if turns else 0.0,
                "all_mouths_closed_at_boundary": True,
            },
        },
        "bindings": bindings,
        "present_subject_keys": present,
        "dialogue_turns": dialogue_turns,
        "intentional_vocal_events": [],
        "clip_mode": "ACTION",
        "first_speaker": first_spk,
        "last_speaker": last_spk,
        "silent_tail_seconds": 0.6 if turns else 0.0,
        "scene_id": scene_id,
    }


def create_episode(title: str, *, scene_id: str, switch_mode: str = "short", auto_reroll: bool = False,
                   trim_continuation: bool = True) -> dict[str, Any]:
    ep = api("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
        "title": title, "target_runtime_sec": 60,
        "bible": {"title": title, "target_runtime_sec": 60},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    h3_test_flag.arm(90, episode_ids=[ep["id"]], note=f"ep:{title}")
    eid = ep["id"]
    api("PUT", f"/episodes/{eid}/prompt-compiler", {
        "prompt_compiler": "v3",
        "default_scene_id": scene_id,
        "options": {
            "switch_mode": switch_mode,
            "auto_reroll": auto_reroll,
            "empty_style": "positive",
            "lead_style": "budget",
            "trim_continuation": trim_continuation,
        },
    })
    st = api("GET", f"/story/episodes/{eid}/structure")
    rev = st["revision"]
    act_st = api("POST", f"/story/episodes/{eid}/acts", {
        "expected_revision": rev, "idempotency_key": f"act-{eid}",
        "title": "H3-3b5 Act", "target_runtime_sec": 60,
    })
    act_id = act_st["acts"][0]["id"]
    sc_st = api("POST", f"/story/acts/{act_id}/scenes", {
        "expected_revision": act_st["revision"], "idempotency_key": f"scene-{eid}",
        "title": "Harbor", "location": scene_id, "target_runtime_sec": 60, "estimated_clip_budget": 4,
        "transition": {"execution_transition": "NEW_SCENE_REESTABLISH"},
    })
    sc_id = sc_st["acts"][0]["scenes"][0]["id"]
    bt_st = api("POST", f"/story/scenes/{sc_id}/beats", {
        "expected_revision": sc_st["revision"], "idempotency_key": f"beat-{eid}",
        "title": "H3-3b5 Beat", "min_clip_budget": 1, "target_clip_budget": 4, "max_clip_budget": 12,
        "speech_requirement": "OPTIONAL",
    })
    beat_id = bt_st["acts"][0]["scenes"][0]["beats"][0]["id"]
    c1 = api("POST", f"/planning/episodes/{eid}/clips", {
        "beat_id": beat_id, "purpose": title,
    })
    return {"episode_id": eid, "scene_id": sc_id, "beat_id": beat_id, "clip1_id": c1["id"]}


def set_scene_transition(episode_id: str, scene_id: str, mode: str) -> None:
    st = api("GET", f"/story/episodes/{episode_id}/structure")
    api("PATCH", f"/story/scenes/{scene_id}", {
        "expected_revision": st["revision"],
        "idempotency_key": f"tr-{scene_id}-{mode}-{st['revision']}",
        "transition": {"execution_transition": mode},
    })


def poll_candidate(cid: str, timeout_s: int = 1200) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        d = api("GET", f"/review/candidates/{cid}/detail")
        if d["status"] in ("REVIEW_PENDING", "FAILED", "APPROVED", "REJECTED"):
            return d
        time.sleep(5)
    raise TimeoutError(f"Candidate {cid} timed out after {timeout_s}s")


def run_autoreroll(cid: str) -> dict[str, Any]:
    cmd = ["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid]
    done = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=1800, env=QC_ENV)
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


def wait_queue_idle(timeout_s: int = 90) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not api("GET", "/pipeline/queue"):
            return
        time.sleep(2)
    raise RuntimeError("Render queue did not drain within timeout")


def render_clip(phase: str, case_key: str, clip_id: str, clip_index: int, spec: dict[str, Any], seed: int,
                *, auto_reroll: bool = False, episode_id: str | None = None) -> dict[str, Any]:
    ensure_budget_available(1)
    wait_queue_idle()
    h3_test_flag.arm(90, [clip_id], f"h3_3b5_{phase}_{case_key}", episode_ids=[episode_id] if episode_id else None)
    prep = api("POST", "/planning/prepare-candidate", {
        "clip_id": clip_id, "spec": spec, "seed": seed,
        "output_prefix": "backend-owned", "latent_prefix": "backend-owned",
    })
    cid0 = prep["candidate_id"]
    api("POST", f"/planning/candidates/{cid0}/submit", {})
    detail0 = poll_candidate(cid0)
    record_render(phase, case_key, clip_index, cid0, {"seed": seed, "attempt": 0, "status": detail0["status"]})

    qc = run_autoreroll(cid0)
    final_cid = qc["final_candidate_id"]
    for extra in qc["history"][1:]:
        record_render(phase, case_key, clip_index, extra["candidate_id"], {
            "attempt": extra["attempt"], "status": extra["status"], "reroll": True,
        })
    detail = api("GET", f"/review/candidates/{final_cid}/detail")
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
        "workflow_snapshot": detail.get("workflow_snapshot"),
    }


def approve_candidate(cid: str) -> None:
    detail = api("GET", f"/review/candidates/{cid}/detail")
    clip_id = detail["clip_id"]
    spec = detail.get("clip_spec") or {}
    turns = spec.get("dialogue_turns") or []
    first_spk = spec.get("first_speaker") or (turns[0].get("speaker_key") if turns else None)
    last_spk = spec.get("last_speaker") or (turns[-1].get("speaker_key") if turns else None)
    if first_spk and last_spk:
        api("PATCH", f"/planning/clips/{clip_id}", {
            "expected_first_speaker": first_spk,
            "expected_last_speaker": last_spk,
        })
    draft = api("GET", f"/review/candidates/{cid}/approval-draft")
    checklist = {k: True for k in draft["checklist"]}
    api("POST", f"/review/candidates/{cid}/approve", {
        "actual_ending_state": draft["proposed_actual_ending_state"],
        "actual_first_speaker": draft.get("proposed_first_speaker") or first_spk,
        "actual_last_speaker": draft.get("proposed_last_speaker") or last_spk,
        "checklist": checklist,
        "ending_confirmation": "MATCHES_PLANNED",
        "confirmed_event_ids": [],
        "exit_condition_met": False,
        "confirmed_memory_deltas": [],
        "confirmed_memory_proposal_ids": [],
    })


def assemble_and_eval(episode_id: str, out_name: str) -> dict[str, Any]:
    h3_test_flag.arm(90, episode_ids=[episode_id], note=f"asm:{out_name}")
    run = api("POST", f"/review/episodes/{episode_id}/assembly/preview", {})
    rid = run["id"]
    for _ in range(120):
        runs = api("GET", f"/review/episodes/{episode_id}/assembly/status")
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
    join_ats = []
    gaps = []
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
    return {
        "assembly_status": cur["status"],
        "preview_path": str(dst) if dst.is_file() else None,
        "media": media,
        "gaps": gaps,
        "join_qc": join_qc,
    }


def archive_episode(episode_id: str) -> None:
    api("POST", f"/studio/episodes/{episode_id}/archive", {})


# ----------------------------------------------------------------------
# Benchmark Suites
# ----------------------------------------------------------------------
D8_CASES = [
    ("D8_wow", [("s2", "I walked all around the harbor this morning to find a quiet place for us."), ("s1", "Really? Wow.")]),
    ("D8_yes", [("s2", "I walked all around the harbor this morning to find a quiet place for us."), ("s1", "Yes!")]),
    ("D8_wait", [("s2", "I walked all around the harbor this morning to find a quiet place for us."), ("s1", "Wait, what?")]),
    ("D8_no", [("s2", "I walked all around the harbor this morning to find a quiet place for us."), ("s1", "No.")]),
]
D1_TURNS = [
    ("s2", "I saved this spot just for us."),
    ("s1", "You really waited here all afternoon?"),
    ("s2", "Of course I waited for you."),
    ("s1", "That is the nicest thing ever."),
]
D3_TURNS = [
    ("s2", "Come and look at the water."),
    ("s1", "I have been watching it all day from the top of the stone wall."),
    ("s2", "Then you already know the secret."),
]
D4_TURNS = [
    ("s1", "Yesterday I found a tiny boat near the wall. It was old, but the paint was bright. "
           "I cleaned it with a wet cloth. Then I pushed it gently into the water. "
           "It floated for a moment and turned around. I think it likes this harbor."),
]


def run_a2() -> dict[str, Any]:
    state_file = EVID / "state_a2.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    log_path = EVID / "renders_a2.jsonl"

    def save_state():
        state_file.write_text(json.dumps(state, indent=1))

    # 1. D8 x 4 variants x seed 99001 x 2 modes (short vs legacy)
    for key, turns in D8_CASES:
        for mode in ("short", "legacy"):
            ckey = f"{key}_{mode}_99001"
            if state.get(ckey, {}).get("done"):
                continue
            spec = base_spec(turns=turns, scene_id="harbor")
            ep = create_episode(f"H3-3b5 A2 {ckey}", scene_id="harbor", switch_mode=mode, auto_reroll=False)
            eid = ep["episode_id"]
            try:
                segs = api("POST", f"/clips/{ep['clip1_id']}/expand-turns", {"spec": spec})["segments"]
                assert len(segs) == 2, f"expected 2 segments for {key}"
                clips_res = []
                for idx, seg in enumerate(segs, 1):
                    if idx == 2:
                        set_scene_transition(eid, ep["scene_id"], "SAME_SCENE_CONTINUATION")
                    r = render_clip("a2", ckey, seg["clip_id"], idx, seg["spec"], 99001 + idx - 1)
                    approve_candidate(r["candidate_id"])
                    clips_res.append({k: r[k] for k in ("candidate_id", "final_qc", "speech_window")})
                    with log_path.open("a") as lf:
                        lf.write(json.dumps({"case": ckey, "mode": mode, "clip_index": idx, **clips_res[-1]}) + "\n")
                asm = assemble_and_eval(eid, f"a2_{ckey}")
                state[ckey] = {"done": True, "episode_id": eid, "mode": mode, "seed": 99001, "clips": clips_res, "assembly": asm}
                save_state()
            finally:
                archive_episode(eid)

    # 2. D1 x 2 seeds (99001, 99002) x 2 modes (short vs legacy)
    for seed in (99001, 99002):
        for mode in ("short", "legacy"):
            ckey = f"D1_{mode}_{seed}"
            if state.get(ckey, {}).get("done"):
                continue
            spec = base_spec(turns=D1_TURNS, scene_id="harbor")
            ep = create_episode(f"H3-3b5 A2 {ckey}", scene_id="harbor", switch_mode=mode, auto_reroll=False)
            eid = ep["episode_id"]
            try:
                segs = api("POST", f"/clips/{ep['clip1_id']}/expand-turns", {"spec": spec})["segments"]
                clips_res = []
                for idx, seg in enumerate(segs, 1):
                    if idx == 2:
                        set_scene_transition(eid, ep["scene_id"], "SAME_SCENE_CONTINUATION")
                    r = render_clip("a2", ckey, seg["clip_id"], idx, seg["spec"], seed + idx - 1)
                    approve_candidate(r["candidate_id"])
                    clips_res.append({k: r[k] for k in ("candidate_id", "final_qc", "speech_window")})
                    with log_path.open("a") as lf:
                        lf.write(json.dumps({"case": ckey, "mode": mode, "clip_index": idx, **clips_res[-1]}) + "\n")
                asm = assemble_and_eval(eid, f"a2_{ckey}")
                state[ckey] = {"done": True, "episode_id": eid, "mode": mode, "seed": seed, "clips": clips_res, "assembly": asm}
                save_state()
            finally:
                archive_episode(eid)

    h3_test_flag.disarm(10)
    return state


def run_b2_h3() -> dict[str, Any]:
    """Step 4 Q1 (H3 T2V empty) and Q2 (H3 I2V empty with plate 53005)."""
    state_file = EVID / "state_b2_h3.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    log_path = EVID / "renders_b_h3.jsonl"
    EVID.mkdir(parents=True, exist_ok=True)
    VIDEOS.mkdir(parents=True, exist_ok=True)

    # Note: Q2 tests H3 T2VA/Ref2VA vs Q2 I2V. Let's check existing workflow profiles or harbor_empty vs harbor_empty_ref first!
    # Wait: run_b2_h3 runs Q1 (harbor_empty, NO reference picture, pure T2V empty) on 4 seeds 99101..99104.
    # For Q2, remember we must verify workflow_profile_id for minimax_h3_fl2va I2V with 53005.png separately in Step 4!
    spec = base_spec(
        turns=[], scene_id="harbor_empty",
        camera="Wide establishing shot holds steady across the sunlit stone harbor quay",
        actions="Gentle waves shimmer beside moored wooden fishing boats while gulls glide quietly in the distance.",
        present=[],
    )
    for seed in (99101, 99102, 99103, 99104):
        ckey = f"Q1_t2v_{seed}"
        if state.get(ckey, {}).get("done"):
            continue
        ep = create_episode(f"H3-3b5 B2 {ckey}", scene_id="harbor_empty", switch_mode="short", auto_reroll=False)
        eid = ep["episode_id"]
        try:
            r = render_clip("b2_q1", ckey, ep["clip1_id"], 1, spec, seed)
            p_res = json.loads(subprocess.run(
                ["/mnt/c/ai_tools/agent/h3-people-qc", r["video_path"]],
                capture_output=True, text=True, check=True, timeout=600, env=QC_ENV,
            ).stdout)[0]
            dst = VIDEOS / f"{ckey}.mp4"
            if Path(r["video_path"]).is_file():
                shutil.copy2(r["video_path"], dst)
            rec = {"done": True, "episode_id": eid, "seed": seed, "candidate_id": r["candidate_id"],
                   "video_path": str(dst), "people_qc": p_res}
            state[ckey] = rec
            state_file.write_text(json.dumps(state, indent=1))
            with log_path.open("a") as lf:
                lf.write(json.dumps(rec) + "\n")
        finally:
            archive_episode(eid)
    h3_test_flag.disarm(10)
    return state


def run_c(empty_scene_id: str = "harbor_empty") -> dict[str, Any]:
    """Step 5 C Regression (auto_reroll=True): D1x2, D3x2, D4x2, D8x4, Emptyx4."""
    state_file = EVID / "state_c.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    log_path = EVID / "renders_c.jsonl"

    cases: list[tuple[str, list[tuple[str, str]], int, str]] = [
        ("D1_99201", D1_TURNS, 99201, "harbor"),
        ("D1_99202", D1_TURNS, 99202, "harbor"),
        ("D3_99201", D3_TURNS, 99201, "harbor"),
        ("D3_99202", D3_TURNS, 99202, "harbor"),
        ("D4_99201", D4_TURNS, 99201, "harbor"),
        ("D4_99202", D4_TURNS, 99202, "harbor"),
    ]
    for d8k, d8t in D8_CASES:
        cases.append((f"{d8k}_99201", d8t, 99201, "harbor"))
    for s in (99201, 99202, 99203, 99204):
        cases.append((f"Empty_{s}", [], s, empty_scene_id))

    for ckey, turns, seed, sc_id in cases:
        if state.get(ckey, {}).get("done"):
            continue
        spec = base_spec(
            turns=turns, scene_id=sc_id,
            camera=("Wide establishing shot holds steady across the sunlit stone harbor quay" if not turns
                    else "Medium two-shot, camera holds steady on both characters"),
            actions=("Gentle waves shimmer beside moored wooden fishing boats while gulls glide cleanly across the sky." if not turns
                     else "They stand side by side at the harbor rail, speaking naturally."),
            present=([] if not turns else ["s1", "s2"]),
        )
        ep = create_episode(f"H3-3b5 C {ckey}", scene_id=sc_id, switch_mode="short", auto_reroll=True)
        eid = ep["episode_id"]
        try:
            segs = api("POST", f"/clips/{ep['clip1_id']}/expand-turns", {"spec": spec})["segments"]
            if not segs:
                segs = [{"clip_id": ep["clip1_id"], "spec": spec}]
            clips_res = []
            for idx, seg in enumerate(segs, 1):
                if idx == 2:
                    set_scene_transition(eid, ep["scene_id"], "SAME_SCENE_CONTINUATION")
                r = render_clip("c", ckey, seg["clip_id"], idx, seg["spec"], seed + idx - 1, auto_reroll=True)
                approve_candidate(r["candidate_id"])
                extra_qc: dict[str, Any] = {}
                if not turns and Path(r["video_path"]).is_file():
                    p_out = subprocess.check_output(
                        ["/mnt/c/ai_tools/agent/h3-people-qc", r["video_path"]],
                        text=True, timeout=600, env=QC_ENV,
                    )
                    extra_qc["people_qc"] = json.loads(p_out)[0]
                    dst_v = VIDEOS / f"c_{ckey}.mp4"
                    VIDEOS.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(r["video_path"], dst_v)
                    extra_qc["saved_video"] = str(dst_v)
                clips_res.append({
                    k: r[k] for k in ("candidate_id", "rerolls", "final_qc", "speech_window", "video_path")
                } | extra_qc)
                with log_path.open("a") as lf:
                    lf.write(json.dumps({"case": ckey, "clip_index": idx, **clips_res[-1]}) + "\n")
            asm = assemble_and_eval(eid, f"c_{ckey}")
            state[ckey] = {"done": True, "episode_id": eid, "seed": seed, "clips": clips_res, "assembly": asm}
            state_file.write_text(json.dumps(state, indent=1))
        finally:
            archive_episode(eid)
    h3_test_flag.disarm(10)
    return state


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", required=True, choices=["a2", "b2_q1", "c"])
    ap.add_argument("--empty-scene", default="harbor_empty")
    args = ap.parse_args()
    hr = check_system_headroom()
    print("Headroom:", hr, "Budget:", load_budget()["used"], "/", load_budget()["cap"], flush=True)
    if args.phase == "a2":
        res = run_a2()
        print("A2 complete. cases=", len(res), "budget used=", load_budget()["used"])
    elif args.phase == "b2_q1":
        res = run_b2_h3()
        print("B2 Q1 complete. cases=", len(res), "budget used=", load_budget()["used"])
    elif args.phase == "c":
        res = run_c(args.empty_scene)
        print("C regression complete. cases=", len(res), "budget used=", load_budget()["used"])


if __name__ == "__main__":
    main()
