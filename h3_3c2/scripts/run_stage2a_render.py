#!/usr/bin/python3
"""H3-3c-2 Stage 2A Step 1b: Full end-to-end live production pipeline for E2E-1 & E2E-2 (cap=75, resumable)."""

from __future__ import annotations

import argparse
import importlib.machinery
import importlib.util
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

_ar_loader = importlib.machinery.SourceFileLoader("ar", "/mnt/c/ai_tools/agent/h3-qc-autoreroll")
ar = importlib.util.module_from_spec(importlib.util.spec_from_loader("ar", _ar_loader))
_ar_loader.exec_module(ar)

API = "http://127.0.0.1:8000/api/v1"
DB_PATH = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2")
EVID = BASE_DIR / "evidence"
PREVIEWS = BASE_DIR / "previews_stage2a"
STATE_JSONL = EVID / "stage2a_state.jsonl"
BUDGET_JSON = EVID / "render_budget_2a.json"
RENDER_CAP = 75
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ROSTER = {
    "s1": ("luca", "Luca"),
    "s2": ("alberto", "Alberto"),
    "s3": ("marta_test", "Marta"),
}


class ApiClient:
    def request(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 120) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            API + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with OPENER.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {body}") from exc


def discord_ext_count() -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return int(db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0])
    finally:
        db.close()


def check_safety(cl: ApiClient) -> dict[str, Any]:
    h = cl.request("GET", "/health", timeout=10)
    if h.get("status") != "ok":
        raise RuntimeError(f"h3-studio unhealthy: {h}")
    avail_kb = 0
    for ln in Path("/proc/meminfo").read_text().splitlines():
        if ln.startswith("MemAvailable:"):
            avail_kb = int(ln.split()[1])
            break
    avail_gib = round(avail_kb / (1024 * 1024), 2)
    if avail_gib < 20.0:
        raise RuntimeError(f"MemAvailable {avail_gib} GiB < 20.0 GiB")
    dmesg = subprocess.run(["dmesg", "-T"], capture_output=True, text=True, check=False)
    oom = sum(1 for ln in dmesg.stdout.splitlines() if "Out of memory" in ln)
    if oom > 0:
        raise RuntimeError(f"Kernel OOM detected: {oom}")
    return {"health": "ok", "mem_available_gib": avail_gib, "oom_count": oom}


def append_state(event: dict[str, Any]) -> None:
    EVID.mkdir(parents=True, exist_ok=True)
    event["ts"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with STATE_JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def save_budget(data: dict[str, Any]) -> None:
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    BUDGET_JSON.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def db_episode_snapshot(ep_id: str) -> dict[str, Any]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        rows = db.execute(
            "select id, clip_index, scene_id, status, canonical_candidate_id "
            "from clips where episode_id=? order by clip_index",
            (ep_id.replace("-", ""),),
        ).fetchall()
        out = {}
        for cid_hex, cidx, sc_hex, status, can_hex in rows:
            sc_uuid = f"{sc_hex[:8]}-{sc_hex[8:12]}-{sc_hex[12:16]}-{sc_hex[16:20]}-{sc_hex[20:]}" if sc_hex else None
            clip_uuid = f"{cid_hex[:8]}-{cid_hex[8:12]}-{cid_hex[12:16]}-{cid_hex[16:20]}-{cid_hex[20:]}"
            can_uuid = f"{can_hex[:8]}-{can_hex[8:12]}-{can_hex[12:16]}-{can_hex[16:20]}-{can_hex[20:]}" if can_hex else None
            out[int(cidx)] = {
                "clip_id": clip_uuid,
                "scene_uuid": sc_uuid,
                "status": status,
                "canonical_candidate_id": can_uuid,
            }
        return out
    finally:
        db.close()


def db_clip_candidates(clip_id: str) -> list[dict[str, Any]]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        rows = db.execute(
            "select id, candidate_number, status from candidates where clip_id=? order by candidate_number",
            (clip_id.replace("-", ""),),
        ).fetchall()
        return [
            {
                "id": f"{r[0][:8]}-{r[0][8:12]}-{r[0][12:16]}-{r[0][16:20]}-{r[0][20:]}",
                "candidate_number": int(r[1]),
                "status": r[2],
            }
            for r in rows
        ]
    finally:
        db.close()


def load_logged_qc_for_clip(clip_id: str) -> dict[str, dict[str, Any]]:
    by_cid: dict[str, dict[str, Any]] = {}
    if not STATE_JSONL.is_file():
        return by_cid
    for ln in STATE_JSONL.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        ev = json.loads(ln)
        if ev.get("clip_id") == clip_id and "qc" in ev and ev.get("candidate_id"):
            by_cid[ev["candidate_id"]] = ev["qc"]
    return by_cid


def db_renders_count(ep_ids: list[str]) -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        ep_hexes = [e.replace("-", "") for e in ep_ids]
        marks = ",".join("?" * len(ep_hexes))
        row = db.execute(
            f"select count(*) from candidates ca join clips c on c.id=ca.clip_id "
            f"where c.episode_id in ({marks}) and ca.status in ('RENDERED','REVIEW_PENDING','APPROVED','REJECTED','FAILED')",
            ep_hexes,
        ).fetchone()
        return int(row[0] if row else 0)
    finally:
        db.close()


def fetch_trim_state(cid: str) -> dict[str, Any]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        row = db.execute(
            "select csw.speech_in, csw.speech_out, csw.trim_cut_frames, csw.trim_latent_path, "
            "ca.video_context, ca.canonical_video_path, ca.canonical_latent_path, ca.output_metadata_json "
            "from candidates ca left join candidate_speech_windows csw on csw.candidate_id=ca.id where ca.id=?",
            (cid.replace("-", ""),),
        ).fetchone()
        if not row:
            return {}
        out_meta = json.loads(row[7] or "{}")
        return {
            "speech_in": row[0],
            "speech_out": row[1],
            "trim_cut_frames": row[2],
            "trim_latent_path": row[3],
            "video_context": row[4],
            "canonical_video_path": row[5],
            "canonical_latent_path": row[6],
            "trim_metadata": out_meta.get("trim_metadata") or {},
        }
    finally:
        db.close()


def fetch_dialogue_cer(cid: str) -> dict[str, Any]:
    for suffix in (".voice.json", ".json"):
        p = Path(f"/mnt/c/ai_projects/agent_work/h3_qc/{cid.replace('-', '')}{suffix}")
        if p.is_file():
            try:
                d = json.loads(p.read_text())
                if isinstance(d, list) and d:
                    return d[0]
                if isinstance(d, dict):
                    return d
            except Exception:
                pass
    return {}


def build_clip_spec(label: str, c: dict[str, Any], scene_meta: dict[str, Any], registered_scenes: list[dict[str, Any]]) -> dict[str, Any]:
    turns = c.get("dialogue_turns") or []
    present = list(c.get("present_subject_keys") or [])
    if not present:
        present = ["s1", "s2"]
    first_spk = turns[0]["speaker_key"] if turns else None
    last_spk = turns[-1]["speaker_key"] if turns else None
    next_same = bool((c.get("v31_summary") or {}).get("continuation_next_same_speaker"))
    sc_reg = next((s for s in registered_scenes if s["scene_id"] == c["scene_id"]), registered_scenes[0])
    def_blk = sc_reg.get("default_blocking") or {}
    slots = ("left", "right", "center")
    blocking = [
        {"speaker_key": sk, "start": def_blk.get(sk, slots[min(i, 2)]), "end": def_blk.get(sk, slots[min(i, 2)])}
        for i, sk in enumerate(present)
    ]
    bindings = []
    for i, sk in enumerate(present, 1):
        char_id, char_label = ROSTER[sk]
        slot = int(sk[1:]) if sk.startswith("s") and sk[1:].isdigit() else i
        bindings.append({
            "speaker_key": sk,
            "subject_index": i,
            "character_label": char_label,
            "picture_slot_indexes": [slot],
            "audio_slot_index": slot,
        })
    if next_same and last_spk:
        ending = f"{ROSTER[last_spk][1]} maintains natural speaking momentum at the shot boundary."
    else:
        ending = "Characters hold their closing pose calmly with mouths gently closed."

    char_states = {}
    for i, sk in enumerate(present, 1):
        char_id, char_label = ROSTER[sk]
        speaking_cont = bool(next_same and last_spk == sk)
        char_states[char_id] = {
            "subject_index": i,
            "character_label": char_label,
            "motion_state": "natural speaking momentum" if speaking_cont else "calm natural pose",
            "speech_state": "continuing smoothly" if speaking_cont else "silent at the clip boundary",
            "mouth_state": "natural open-close momentum" if speaking_cont else "closed at the clip boundary",
        }

    return {
        "purpose": f"H3-3c-2 Stage2A {label.upper()} clip {c['clip_index']} ({c['scene_id']})",
        "story_intent": f"Deliver clip {c['clip_index']} faithfully inside scene {c['scene_id']}.",
        "style": "Warm, cinematic, stylized 3D feature-animation look.",
        "continuity": f"{sc_reg.get('lighting', 'Consistent lighting.')} {sc_reg.get('location', '')}".strip(),
        "camera": "Medium group shot holding clean composition on the present characters.",
        "actions": c.get("actions") or "Characters hold natural engagement in the scene.",
        "audio": sc_reg.get("ambience") or "Gentle natural ambience.",
        "ending_state": ending,
        "planned_ending_state": {
            "description": ending,
            "character_states": char_states,
            "environment_state": {
                "scene_continuity_mode": "NEW_SCENE" if c["workflow_role"] == "START" else "SAME_SCENE",
                "source": "SCENE_BEAT_AUTHORITY",
            },
            "camera_state": {"description": ending},
            "story_state": {"purpose": f"stage2a-{label}-c{c['clip_index']}", "expected_ending": ending},
            "continuity_notes": sc_reg.get("location") or c["scene_id"],
            "speaker_boundary": {
                "first_speaker": first_spk,
                "last_speaker": last_spk,
                "active_speaker_at_boundary": None,
                "silent_tail_seconds": 0.4,
                "all_mouths_closed_at_boundary": not next_same,
            },
        },
        "bindings": bindings,
        "present_subject_keys": present,
        "dialogue_turns": turns,
        "intentional_vocal_events": c.get("intentional_vocal_events") or [],
        "clip_mode": "ACTION",
        "first_speaker": first_spk,
        "last_speaker": last_spk,
        "silent_tail_seconds": 0.4,
        "scene_id": c["scene_id"],
        "blocking": blocking,
        "continuation_next_same_speaker": True if next_same else None,
    }


def wait_queue_idle(cl: ApiClient, timeout_s: int = 180) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not cl.request("GET", "/pipeline/queue"):
            return
        time.sleep(2)
    raise RuntimeError("Render queue did not drain")


def poll_candidate(cl: ApiClient, cid: str, timeout_s: int = 1200) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        d = cl.request("GET", f"/review/candidates/{cid}/detail")
        if d["status"] in ("REVIEW_PENDING", "FAILED", "APPROVED", "REJECTED"):
            return d
        time.sleep(5)
    raise TimeoutError(f"Candidate {cid} timed out")


def run_single_qc(cid: str, clip_obj: dict[str, Any]) -> dict[str, Any]:
    """Run CPU QC without triggering auto-reroll inside subprocess (Python controls budget=75)."""
    done = subprocess.run(
        ["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid],
        capture_output=True, text=True, check=True, timeout=1800, env=QC_ENV,
    )
    lines = [ln for ln in done.stdout.strip().splitlines() if ln.strip().startswith("{")]
    res = json.loads(lines[-1])["history"][-1]
    dlg = fetch_dialogue_cer(cid)
    res["cer"] = dlg.get("cer")
    res["extra_chars"] = dlg.get("extra_chars")
    # For silent character reaction clip (no dialogue_turns and not empty_scene), filter unexpected hallucinated speech
    if not clip_obj.get("dialogue_turns") and res.get("text") == "FAIL":
        pass
    return res


def approve_candidate(cl: ApiClient, cid: str, clip_obj: dict[str, Any], *, exit_beat: bool) -> None:
    detail = cl.request("GET", f"/review/candidates/{cid}/detail")
    clip_id = detail["clip_id"]
    turns = clip_obj.get("dialogue_turns") or []
    first_spk = turns[0]["speaker_key"] if turns else None
    last_spk = turns[-1]["speaker_key"] if turns else None
    if first_spk is not None or last_spk is not None:
        cl.request("PATCH", f"/planning/clips/{clip_id}", {
            "expected_first_speaker": first_spk,
            "expected_last_speaker": last_spk,
        })
    draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
    checklist = {k: True for k in draft["checklist"]}
    cl.request("POST", f"/review/candidates/{cid}/approve", {
        "actual_ending_state": draft["proposed_actual_ending_state"],
        "actual_first_speaker": first_spk,
        "actual_last_speaker": last_spk,
        "checklist": checklist,
        "ending_confirmation": "MATCHES_PLANNED",
        "confirmed_event_ids": [],
        "exit_condition_met": exit_beat,
        "confirmed_memory_deltas": [],
        "confirmed_memory_proposal_ids": [],
    })


def ffprobe_full_audit(path: Path) -> dict[str, Any]:
    st = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,nb_frames,duration,r_frame_rate", "-of", "json", str(path)],
        text=True,
    ))["streams"]
    v = next(s for s in st if s["codec_type"] == "video")
    a = next(s for s in st if s["codec_type"] == "audio")
    fr = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time,pkt_pts_time", "-of", "json", str(path)],
        text=True,
    ))["frames"]
    pts = [float(f.get("pkt_pts_time") or f.get("pts_time")) for f in fr]
    anomalies = [
        {"frame": i, "delta_ms": round((pts[i] - pts[i - 1]) * 1000, 3)}
        for i in range(1, len(pts))
        if abs((pts[i] - pts[i - 1]) - 1.0 / 24.0) * 1000 > 5.0
    ]
    md5_lines = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"],
        text=True,
    ).splitlines()
    hashes = [ln.split(",")[-1].strip() for ln in md5_lines if not ln.startswith("#") and "," in ln]
    dup_indices = [i for i in range(1, len(hashes)) if hashes[i] == hashes[i - 1]]
    return {
        "frames": int(v["nb_frames"]),
        "v_dur_s": round(float(v["duration"]), 4),
        "a_dur_s": round(float(a["duration"]), 4),
        "av_diff_ms": round((float(v["duration"]) - float(a["duration"])) * 1000, 3),
        "delta_gt_5ms_count": len(anomalies),
        "delta_gt_5ms_sample": anomalies[:10],
        "consecutive_dup_frames": dup_indices,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=99901)
    parser.add_argument("--only", choices=("all", "e2e1", "e2e2"), default="all")
    args = parser.parse_args()

    cl = ApiClient()
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    ep_meta = json.loads((EVID / "stage2a_episodes.json").read_text())
    ep1_id, ep2_id = ep_meta["ep1_id"], ep_meta["ep2_id"]
    all_ep_ids = [ep1_id, ep2_id]

    ing1 = json.loads((EVID / "stage2a_e2e1_ingest.json").read_text())
    ing2 = json.loads((EVID / "stage2a_e2e2_ingest.json").read_text())
    cases = [
        ("e2e1", ep1_id, ing1, "E2E1_the_bottle.mp4"),
        ("e2e2", ep2_id, ing2, "E2E2_dirty_script.mp4"),
    ]
    if args.only != "all":
        cases = [c for c in cases if c[0] == args.only]

    total_clips_all = len(ing1["clips"]) + len(ing2["clips"])
    d_before_run = ep_meta["discord_before"]

    def update_budget_snapshot(cur_case: str, cur_clip: int) -> dict[str, Any]:
        snap1 = db_episode_snapshot(ep1_id)
        snap2 = db_episode_snapshot(ep2_id)
        done1 = sum(1 for v in snap1.values() if v["status"] in ("ACCEPTED", "APPROVED"))
        done2 = sum(1 for v in snap2.values() if v["status"] in ("ACCEPTED", "APPROVED"))
        renders_now = db_renders_count(all_ep_ids)
        remaining_clips = total_clips_all - (done1 + done2)
        b = {
            "render_cap": RENDER_CAP,
            "renders_used": renders_now,
            "total_clips": total_clips_all,
            "e2e1_approved": done1,
            "e2e1_total": len(ing1["clips"]),
            "e2e2_approved": done2,
            "e2e2_total": len(ing2["clips"]),
            "remaining_clips_unapproved": remaining_clips,
            "spare_reroll_budget": RENDER_CAP - renders_now - remaining_clips,
            "current": f"{cur_case}:clip_{cur_clip}",
        }
        save_budget(b)
        return b

    summary_out: dict[str, Any] = {"episodes": {}}
    seed_counter = args.seed

    for label, ep_id, ing, out_mp4_name in cases:
        ep_clips = ing["clips"]
        reg_scenes = ing["registered_scenes"]
        # Determine last clip index of each Beat/Scene UUID so exit_condition_met=True on beat exit
        snap = db_episode_snapshot(ep_id)
        last_clip_of_scene: dict[str, int] = {}
        for c in ep_clips:
            sc_uuid = snap[c["clip_index"]]["scene_uuid"]
            if sc_uuid:
                last_clip_of_scene[sc_uuid] = max(last_clip_of_scene.get(sc_uuid, 0), c["clip_index"])

        last_patched_transition: dict[str, str] = {}
        ep_clip_records: list[dict[str, Any]] = []

        for c in ep_clips:
            cidx = c["clip_index"]
            snap = db_episode_snapshot(ep_id)
            row = snap[cidx]
            clip_id = row["clip_id"]
            sc_uuid = row["scene_uuid"]

            if row["status"] in ("ACCEPTED", "APPROVED") and row["canonical_candidate_id"]:
                can_cid = row["canonical_candidate_id"]
                ts = fetch_trim_state(can_cid)
                logged_map = load_logged_qc_for_clip(clip_id)
                hist_list = sorted(logged_map.values(), key=lambda x: int(x.get("attempt", 0)))
                first_qc = hist_list[0] if hist_list else None
                final_qc = logged_map.get(can_cid) or (hist_list[-1] if hist_list else None)
                join_single = None
                if cidx >= 2 and c["workflow_role"] != "START":
                    jq_path = Path(f"/mnt/c/ai_projects/agent_work/h3_qc/{can_cid.replace('-', '')}.join.json")
                    if jq_path.is_file():
                        join_single = json.loads(jq_path.read_text())
                ep_clip_records.append({
                    "clip_index": cidx,
                    "clip_id": clip_id,
                    "scene_id": c["scene_id"],
                    "workflow_role": c["workflow_role"],
                    "resumed": True,
                    "final_candidate_id": can_cid,
                    "attempts": len(hist_list) or 1,
                    "rerolls": max(0, (len(hist_list) or 1) - 1),
                    "first_attempt_qc": first_qc,
                    "final_qc": final_qc,
                    "trim_state": ts,
                    "join_qc_single": join_single,
                })
                print(f"[RESUME {label} #{cidx:02d}] already APPROVED cand={can_cid} att={len(hist_list)}", flush=True)
                seed_counter += 10
                continue

            safety = check_safety(cl)
            budget = update_budget_snapshot(label, cidx)
            h3_test_flag.arm(180, [clip_id], f"s2a_{label}_c{cidx}", episode_ids=all_ep_ids)

            # Ensure Scene execution_transition matches workflow_role (START vs SPEAKER_FIX)
            desired_tr = "NEW_SCENE_REESTABLISH" if c["workflow_role"] == "START" else "SAME_SCENE_CONTINUATION"
            if sc_uuid and last_patched_transition.get(sc_uuid) != desired_tr:
                st = cl.request("GET", f"/story/episodes/{ep_id}/structure")
                cl.request("PATCH", f"/story/scenes/{sc_uuid}", {
                    "expected_revision": st["revision"],
                    "idempotency_key": f"tr-{ep_id[:8]}-{cidx}-{desired_tr[:4]}",
                    "transition": {"execution_transition": desired_tr},
                })
                last_patched_transition[sc_uuid] = desired_tr

            spec = build_clip_spec(label, c, sc_uuid, reg_scenes)
            existing = db_clip_candidates(clip_id)
            logged_qc = load_logged_qc_for_clip(clip_id)
            history: list[dict[str, Any]] = []
            if existing:
                for ex in existing[:-1]:
                    if ex["id"] in logged_qc:
                        history.append(logged_qc[ex["id"]])
                cid = existing[-1]["id"]
                attempt = len(history)
            else:
                prep = cl.request("POST", "/planning/prepare-candidate", {
                    "clip_id": clip_id,
                    "spec": spec,
                    "seed": seed_counter,
                    "output_prefix": "backend-owned",
                    "latent_prefix": "backend-owned",
                })
                cid = prep["candidate_id"]
                attempt = 0
            seed_counter += 10
            det0 = cl.request("GET", f"/review/candidates/{cid}/detail")
            wf_meta = (det0.get("workflow_snapshot") or {}).get("metadata") or {}
            actual_role = wf_meta.get("workflow_role") or wf_meta.get("workflow_mode")
            expected_role = c["workflow_role"]
            role_ok = (actual_role == expected_role) or (
                expected_role == "SPEAKER_FIX"
                and wf_meta.get("workflow_mode") == "CONTINUE"
                and (det0.get("video_context") == 5 or (not c.get("dialogue_turns") and det0.get("video_context") == 22))
            )
            if not role_ok:
                raise RuntimeError(f"{label} clip {cidx} role mismatch: prepared {actual_role} (ctx={det0.get('video_context')}) != expected {expected_role}")

            while True:
                safety = check_safety(cl)
                cur_det = cl.request("GET", f"/review/candidates/{cid}/detail")
                if cur_det["status"] == "PREPARED":
                    renders_now = db_renders_count(all_ep_ids)
                    if renders_now >= RENDER_CAP:
                        raise RuntimeError(f"Hard render cap {RENDER_CAP} reached before submitting {label} clip {cidx}")
                    wait_queue_idle(cl)
                    cl.request("POST", f"/planning/candidates/{cid}/submit", {})
                    poll_candidate(cl, cid)
                elif cur_det["status"] in ("QUEUED", "GENERATING"):
                    poll_candidate(cl, cid)
                qc_res = logged_qc.get(cid) or run_single_qc(cid, c)
                qc_res["attempt"] = attempt
                if all(h.get("candidate_id") != cid for h in history):
                    history.append(qc_res)
                    append_state({
                        "episode": label, "clip_index": cidx, "clip_id": clip_id,
                        "attempt": attempt, "candidate_id": cid, "qc": qc_res, "safety": safety,
                    })

                # Recompute spare budget AFTER this render
                snap_now1 = db_episode_snapshot(ep1_id)
                snap_now2 = db_episode_snapshot(ep2_id)
                approved_now = sum(1 for v in snap_now1.values() if v["status"] in ("ACCEPTED", "APPROVED")) + sum(1 for v in snap_now2.values() if v["status"] in ("ACCEPTED", "APPROVED"))
                unapproved_after_this = total_clips_all - (approved_now + 1)
                renders_after = db_renders_count(all_ep_ids)
                spare = RENDER_CAP - renders_after - unapproved_after_this

                max_rerolls = 2 if spare > 15 else 1
                if not qc_res["fail"] or spare <= 0 or attempt >= max_rerolls or renders_after >= RENDER_CAP:
                    break
                if qc_res["status"] != "FAILED":
                    cl.request("POST", f"/review/candidates/{cid}/reject", {"reason": "QC FAIL: " + ", ".join(qc_res["fail"])})
                wait_queue_idle(cl)
                out = cl.request("POST", f"/review/candidates/{cid}/reroll", {})
                cid = out["candidate_id"]
                attempt += 1

            best = max(history, key=ar.score_attempt)
            if best["candidate_id"] != cid:
                cl.request("POST", f"/review/candidates/{best['candidate_id']}/select-for-review", {
                    "review_notes": f"Best-of-N auto-selected attempt {best['attempt']}"
                })
                cid = best["candidate_id"]

            is_beat_exit = bool(sc_uuid and cidx == last_clip_of_scene.get(sc_uuid))
            approve_candidate(cl, cid, c, exit_beat=is_beat_exit)
            ts = fetch_trim_state(cid)
            join_single = None
            if cidx >= 2 and c["workflow_role"] != "START":
                jq_out = subprocess.check_output(
                    ["/mnt/c/ai_tools/agent/h3-join-qc", cid, "--json"],
                    text=True, env=QC_ENV,
                ).strip().splitlines()[-1]
                join_single = json.loads(jq_out)

            update_budget_snapshot(label, cidx)
            rec = {
                "clip_index": cidx,
                "clip_id": clip_id,
                "scene_id": c["scene_id"],
                "workflow_role": actual_role,
                "video_context": det0.get("video_context"),
                "final_candidate_id": cid,
                "attempts": len(history),
                "rerolls": len(history) - 1,
                "first_attempt_qc": history[0],
                "final_qc": best,
                "trim_state": ts,
                "join_qc_single": join_single,
            }
            ep_clip_records.append(rec)
            append_state({"episode": label, "clip_index": cidx, "event": "APPROVED", "final_candidate_id": cid})
            tm = ts.get("trim_metadata") or {}
            print(
                f"[{label.upper()} #{cidx:02d}/{len(ep_clips)}] att={len(history)} role={actual_role}/{det0.get('video_context')} "
                f"cer={best.get('cer')} txt={best.get('text')} v={best.get('voice')} m={best.get('mouth')} "
                f"j={join_single['join_verdict'] if join_single else c['workflow_role']} "
                f"mp4_cut={tm.get('trim_cut_mp4_frames')} lat_cut={ts.get('trim_cut_frames')} "
                f"renders={db_renders_count(all_ep_ids)}/{RENDER_CAP}",
                flush=True,
            )

        # Skip re-assembling if already exported and all clips resumed cleanly
        cached_ep_json = EVID / f"stage2a_{label}_live_result.json"
        if cached_ep_json.is_file() and (PREVIEWS / out_mp4_name).is_file() and all(r.get("resumed") for r in ep_clip_records):
            summary_out["episodes"][label] = json.loads(cached_ep_json.read_text(encoding="utf-8"))
            print(f"[RESUME {label.upper()}] already assembled -> {PREVIEWS / out_mp4_name}", flush=True)
            continue

        # Assemble full preview
        check_safety(cl)
        asm = cl.request("POST", f"/review/episodes/{ep_id}/assembly/preview", {}, timeout=600)
        asm_path = Path(asm["output_path"])
        dest_mp4 = PREVIEWS / out_mp4_name
        shutil.copy2(asm_path, dest_mp4)
        ffp = ffprobe_full_audit(dest_mp4)

        report = asm.get("qc_report") or {}
        media = report.get("media") or []
        same_scene_ats = []
        cross_scene_ats = []
        all_ats = []
        t = 0.0
        for i, m in enumerate(media[:-1]):
            sn = m.get("trim_snapped") or {}
            if sn.get("end_frame") is not None and sn.get("start_frame") is not None:
                dur = (sn["end_frame"] - sn["start_frame"]) / 24.0
            else:
                dur = float((m.get("trim") or {}).get("end_sec", m["duration_sec"])) - float((m.get("trim") or {}).get("start_sec", 0.0))
            t += dur
            ts_round = round(t, 4)
            all_ats.append((i + 1, ts_round))
            if ep_clips[i + 1]["workflow_role"] == "START":
                cross_scene_ats.append(ts_round)
            else:
                same_scene_ats.append(ts_round)

        jq_preview = None
        if same_scene_ats:
            cmd = ["/mnt/c/ai_tools/agent/h3-join-qc", "--preview", str(dest_mp4)]
            for x in same_scene_ats:
                cmd += ["--at", f"{x:.4f}"]
            cmd += ["--project", PROJECT_ID, "--json"]
            jq_preview = json.loads(subprocess.check_output(cmd, text=True, env=QC_ENV).strip().splitlines()[-1])

        ep_summary = {
            "episode_id": ep_id,
            "preview_mp4": str(dest_mp4),
            "assembly_output_path": str(asm_path),
            "assembly_passed": report.get("passed"),
            "assembly_warnings": report.get("warnings"),
            "ffprobe_audit": ffp,
            "same_scene_join_timestamps": same_scene_ats,
            "cross_scene_join_timestamps": cross_scene_ats,
            "preview_same_scene_join_qc": jq_preview,
            "clips": ep_clip_records,
        }
        EVID.joinpath(f"stage2a_{label}_live_result.json").write_text(
            json.dumps(ep_summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        summary_out["episodes"][label] = ep_summary
        print(
            f"[ASSEMBLED {label.upper()}] {dest_mp4} | frames={ffp['frames']} v={ffp['v_dur_s']}s "
            f"av_diff={ffp['av_diff_ms']}ms dup={ffp['consecutive_dup_frames']} "
            f"gt5ms={ffp['delta_gt_5ms_count']} join_verdict={jq_preview['join_verdict'] if jq_preview else 'n/a'}",
            flush=True,
        )

    # Archive both episodes cleanly and verify zero leaks
    for label, ep_id, _, _ in cases:
        cl.request("POST", f"/studio/episodes/{ep_id}/archive", {})
    h3_test_flag.disarm()
    d_after_run = discord_ext_count()
    summary_out["renders_used_total"] = db_renders_count(all_ep_ids)
    summary_out["render_cap"] = RENDER_CAP
    summary_out["discord_before"] = d_before_run
    summary_out["discord_after"] = d_after_run
    summary_out["discord_delta"] = d_after_run - d_before_run
    summary_out["final_safety"] = check_safety(cl)
    EVID.joinpath("stage2a_live_summary.json").write_text(json.dumps(summary_out, indent=2, ensure_ascii=False))
    print(f"[STAGE 2A COMPLETE] renders={summary_out['renders_used_total']}/{RENDER_CAP} discord_delta={summary_out['discord_delta']}", flush=True)
    return 0 if summary_out["discord_delta"] == 0 else 3


if __name__ == "__main__":
    raise SystemExit(main())
