#!/usr/bin/python3
"""H3-3c-2 Phase 1c Step 3.2: Fresh 3-clip same-speaker monologue render verify (strict cap=6)."""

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
PREVIEWS = BASE_DIR / "previews_syncfix"
RENDER_CAP = 6
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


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


def discord_count() -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return int(db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0])
    finally:
        db.close()


def check_headroom() -> dict[str, Any]:
    avail_kb = 0
    for ln in Path("/proc/meminfo").read_text().splitlines():
        if ln.startswith("MemAvailable:"):
            avail_kb = int(ln.split()[1])
            break
    avail_gib = round(avail_kb / (1024 * 1024), 2)
    dmesg = subprocess.run(["dmesg", "-T"], capture_output=True, text=True, check=False)
    oom = sum(1 for ln in dmesg.stdout.splitlines() if "Out of memory" in ln)
    if avail_gib < 18.0:
        raise RuntimeError(f"MemAvailable {avail_gib} GiB < 18.0 GiB")
    if oom > 0:
        raise RuntimeError(f"Kernel OOM count={oom}")
    return {"mem_available_gib": avail_gib, "oom_count": oom}


def wait_queue_idle(cl: ApiClient, timeout_s: int = 120) -> None:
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
        tm = out_meta.get("trim_metadata") or {}
        return {
            "speech_in": row[0],
            "speech_out": row[1],
            "trim_cut_frames": row[2],
            "trim_latent_path": row[3],
            "video_context": row[4],
            "canonical_video_path": row[5],
            "canonical_latent_path": row[6],
            "trim_metadata": tm,
        }
    finally:
        db.close()


def run_autoreroll_single_check(cid: str) -> dict[str, Any]:
    done = subprocess.run(
        ["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid],
        capture_output=True, text=True, check=True, timeout=1800, env=QC_ENV,
    )
    lines = [ln for ln in done.stdout.strip().splitlines() if ln.strip().startswith("{")]
    return json.loads(lines[-1])


def make_spec(text: str, *, scene_id: str, next_same: bool, first_clip: bool) -> dict[str, Any]:
    ending = (
        "Alberto maintains natural speaking momentum toward Luca as the frame holds smoothly."
        if next_same
        else "Alberto calmly settles beside the wooden skiff while Luca keeps listening steadily."
    )
    return {
        "purpose": f"H3-3c-2 Phase 1c fresh 3-turn monologue continuity ({scene_id})",
        "story_intent": "Alberto delivers a determined monologue to Luca by the harbor pier.",
        "style": "Warm, cinematic, stylized 3D feature-animation look.",
        "continuity": "Late morning clear harbor sunlight holds across consecutive moments.",
        "camera": "Medium two-shot on the stone harbor pier.",
        "actions": (
            "Alberto leans slightly forward while speaking calmly to Luca on the stone pier."
            if first_clip
            else "Alberto keeps steady engaging posture toward Luca as they stand beside the wooden boat."
        ),
        "audio": "Calm coastal lap of harbor water and light sea breeze.",
        "ending_state": ending,
        "planned_ending_state": {
            "description": ending,
            "character_states": {
                "luca": {
                    "subject_index": 1, "character_label": "Luca",
                    "motion_state": "listening attentively",
                    "speech_state": "silent at the clip boundary",
                    "mouth_state": "closed at the clip boundary",
                },
                "alberto": {
                    "subject_index": 2, "character_label": "Alberto",
                    "motion_state": "natural speaking momentum" if next_same else "calmly settled",
                    "speech_state": "continuing smoothly" if next_same else "silent at the clip boundary",
                    "mouth_state": "natural open-close momentum" if next_same else "closed at the clip boundary",
                },
            },
            "environment_state": {"scene_continuity_mode": "SAME_SCENE", "source": "SCENE_BEAT_AUTHORITY"},
            "camera_state": {"description": ending},
            "story_state": {"purpose": "H3-3c-2-p1c-fresh-verify", "expected_ending": ending},
            "continuity_notes": "Same harbor pier lighting and wardrobe.",
            "speaker_boundary": {
                "first_speaker": "s2", "last_speaker": "s2",
                "active_speaker_at_boundary": None,
                "silent_tail_seconds": 0.4,
                "all_mouths_closed_at_boundary": not next_same,
            },
        },
        "bindings": [
            {"speaker_key": "s1", "subject_index": 1, "character_label": "Luca", "picture_slot_indexes": [1], "audio_slot_index": 1},
            {"speaker_key": "s2", "subject_index": 2, "character_label": "Alberto", "picture_slot_indexes": [2], "audio_slot_index": 2},
        ],
        "present_subject_keys": ["s1", "s2"],
        "dialogue_turns": [{"order": 1, "speaker_key": "s2", "text": text}],
        "intentional_vocal_events": [],
        "clip_mode": "ACTION",
        "first_speaker": "s2",
        "last_speaker": "s2",
        "silent_tail_seconds": 0.4,
        "scene_id": scene_id,
        "blocking": [
            {"speaker_key": "s2", "start": "left", "end": "left"},
            {"speaker_key": "s1", "start": "right", "end": "right"},
        ],
        "continuation_next_same_speaker": True if next_same else None,
    }


TURNS = [
    ("Look, either you step onto this boat with me right now,", True),
    ("or you wait on the shore while I cross the bay alone.", True),
    ("I promised myself I would never hesitate again tonight.", False),
]


def approve_candidate(cl: ApiClient, cid: str, *, exit_beat: bool = False) -> None:
    detail = cl.request("GET", f"/review/candidates/{cid}/detail")
    clip_id = detail["clip_id"]
    cl.request("PATCH", f"/planning/clips/{clip_id}", {"expected_first_speaker": "s2", "expected_last_speaker": "s2"})
    draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
    checklist = {k: True for k in draft["checklist"]}
    cl.request("POST", f"/review/candidates/{cid}/approve", {
        "actual_ending_state": draft["proposed_actual_ending_state"],
        "actual_first_speaker": "s2",
        "actual_last_speaker": "s2",
        "checklist": checklist,
        "ending_confirmation": "MATCHES_PLANNED",
        "confirmed_event_ids": [],
        "exit_condition_met": exit_beat,
        "confirmed_memory_deltas": [],
        "confirmed_memory_proposal_ids": [],
    })


def ffprobe_av(path: Path) -> dict[str, Any]:
    st = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,nb_frames,duration,r_frame_rate", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout)["streams"]
    v = next(s for s in st if s["codec_type"] == "video")
    a = next(s for s in st if s["codec_type"] == "audio")
    fr = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time,pkt_pts_time", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout)["frames"]
    pts = [float(f.get("pkt_pts_time") or f.get("pts_time")) for f in fr]
    max_delta_err = max((abs((pts[i] - pts[i - 1]) - 1 / 24.0) * 1000 for i in range(1, len(pts))), default=0.0)
    return {
        "frames": int(v["nb_frames"]),
        "v_dur_s": round(float(v["duration"]), 4),
        "a_dur_s": round(float(a["duration"]), 4),
        "av_diff_ms": round((float(v["duration"]) - float(a["duration"])) * 1000, 3),
        "max_frame_delta_err_ms": round(max_delta_err, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=99821)
    args = parser.parse_args()

    cl = ApiClient()
    EVID.mkdir(parents=True, exist_ok=True)
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    d_before = discord_count()
    headroom = check_headroom()

    ep_id = None
    renders_used = 0
    try:
        title = "H3-3c-2 P1c Fresh 3Turn Verify"
        ep = cl.request("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
            "title": title, "target_runtime_sec": 30,
            "bible": {"title": title, "target_runtime_sec": 30},
            "settings": {"automation_mode": "MANUAL", "test_run": True},
        })
        ep_id = ep["id"]
        h3_test_flag.arm(90, episode_ids=[ep_id], note="h3_3c2_p1c_fresh")
        cl.request("PUT", f"/episodes/{ep_id}/prompt-compiler", {
            "prompt_compiler": "v3",
            "default_scene_id": "harbor_test",
            "options": {
                "switch_mode": "short",
                "same_speaker_context_mode": "short",
                "auto_reroll": False,
                "empty_style": "positive",
                "lead_style": "budget",
                "trim_continuation": True,
            },
        })
        st = cl.request("GET", f"/story/episodes/{ep_id}/structure")
        act_st = cl.request("POST", f"/story/episodes/{ep_id}/acts", {
            "expected_revision": st["revision"], "idempotency_key": f"act-{ep_id}",
            "title": "Act 1", "target_runtime_sec": 30,
        })
        act_id = act_st["acts"][0]["id"]
        sc_st = cl.request("POST", f"/story/acts/{act_id}/scenes", {
            "expected_revision": act_st["revision"], "idempotency_key": f"sc-{ep_id}",
            "title": "Harbor Pier", "location": "harbor_test", "target_runtime_sec": 30, "estimated_clip_budget": 4,
            "transition": {"execution_transition": "NEW_SCENE_REESTABLISH"},
        })
        sc_id = sc_st["acts"][0]["scenes"][0]["id"]
        bt_st = cl.request("POST", f"/story/scenes/{sc_id}/beats", {
            "expected_revision": sc_st["revision"], "idempotency_key": f"bt-{ep_id}",
            "title": "Monologue Beat", "min_clip_budget": 1, "target_clip_budget": 3, "max_clip_budget": 6,
            "speech_requirement": "REQUIRED",
        })
        beat_id = bt_st["acts"][0]["scenes"][0]["beats"][0]["id"]

        clip_results = []
        for idx, (text, next_same) in enumerate(TURNS, 1):
            c_obj = cl.request("POST", f"/planning/episodes/{ep_id}/clips", {"beat_id": beat_id, "purpose": f"P1c fresh clip {idx}"})
            clip_id = c_obj["id"]
            if idx == 2:
                st2 = cl.request("GET", f"/story/episodes/{ep_id}/structure")
                cl.request("PATCH", f"/story/scenes/{sc_id}", {
                    "expected_revision": st2["revision"], "idempotency_key": f"tr-{ep_id}",
                    "transition": {"execution_transition": "SAME_SCENE_CONTINUATION"},
                })
            spec = make_spec(text, scene_id="harbor_test", next_same=next_same, first_clip=(idx == 1))
            h3_test_flag.arm(90, [clip_id], f"h3_3c2_p1c_c{idx}", episode_ids=[ep_id])
            prep = cl.request("POST", "/planning/prepare-candidate", {
                "clip_id": clip_id, "spec": spec, "seed": args.seed + idx - 1,
                "output_prefix": "backend-owned", "latent_prefix": "backend-owned",
            })
            cid = prep["candidate_id"]
            det0 = cl.request("GET", f"/review/candidates/{cid}/detail")
            wf_meta = (det0.get("workflow_snapshot") or {}).get("metadata") or {}
            trim_cont_input = ((wf_meta.get("continuity_contract") or {}).get("trim_continuation"))

            history = []
            attempt = 0
            while True:
                if renders_used >= RENDER_CAP:
                    raise RuntimeError(f"Hard render cap {RENDER_CAP} reached before submitting clip {idx}")
                wait_queue_idle(cl)
                cl.request("POST", f"/planning/candidates/{cid}/submit", {})
                poll_candidate(cl, cid)
                renders_used += 1
                qc_res = run_autoreroll_single_check(cid)["history"][-1]
                qc_res["attempt"] = attempt
                history.append(qc_res)
                clips_remaining_after_this = len(TURNS) - idx
                spare_budget = RENDER_CAP - renders_used - clips_remaining_after_this
                if not qc_res["fail"] or spare_budget <= 0 or attempt >= 2:
                    break
                if qc_res["status"] != "FAILED":
                    cl.request("POST", f"/review/candidates/{cid}/reject", {"reason": "QC FAIL: " + ", ".join(qc_res["fail"])})
                out = cl.request("POST", f"/review/candidates/{cid}/reroll", {})
                cid = out["candidate_id"]
                attempt += 1

            best = max(history, key=ar.score_attempt)
            if best["candidate_id"] != cid:
                cl.request("POST", f"/review/candidates/{best['candidate_id']}/select-for-review", {
                    "review_notes": f"Best-of-N auto-selected attempt {best['attempt']}"
                })
                cid = best["candidate_id"]

            approve_candidate(cl, cid, exit_beat=(idx == len(TURNS)))
            ts = fetch_trim_state(cid)
            tm = ts.get("trim_metadata") or {}
            so = ts.get("speech_out")
            f_lat = ts.get("trim_cut_frames")
            f_mp4 = tm.get("trim_cut_mp4_frames")
            tail_margin_mp4 = round(f_mp4 / 24.0 - so, 4) if (f_mp4 and so) else None
            # Run standalone h3-join-qc for clip >= 2
            join_single = None
            if idx >= 2:
                jq_out = subprocess.check_output(
                    ["/mnt/c/ai_tools/agent/h3-join-qc", cid, "--json"],
                    text=True, env=QC_ENV,
                ).strip().splitlines()[-1]
                join_single = json.loads(jq_out)
            entry = {
                "clip_index": idx,
                "clip_id": clip_id,
                "final_candidate_id": cid,
                "workflow_role": wf_meta.get("workflow_role"),
                "video_context": det0.get("video_context"),
                "consumed_trim_continuation": trim_cont_input,
                "rerolls": len(history) - 1,
                "renders_total_so_far": renders_used,
                "trim_state": ts,
                "tail_margin_mp4_s": tail_margin_mp4,
                "final_qc": best,
                "join_qc_single": join_single,
            }
            clip_results.append(entry)
            print(
                f"[FRESH clip {idx}] renders={renders_used}/{RENDER_CAP} so={so} "
                f"f_lat={f_lat} f_mp4={f_mp4} ctx={tm.get('source_context_frames')} "
                f"tail_margin={tail_margin_mp4}s best_fail={best['fail']} join={join_single['join_verdict'] if join_single else 'n/a'}",
                flush=True,
            )

        asm = cl.request("POST", f"/review/episodes/{ep_id}/assembly/preview", {})
        asm_path = Path(asm["output_path"])
        dest_mp4 = PREVIEWS / "flow_3turn_fresh.mp4"
        shutil.copy2(asm_path, dest_mp4)
        ffp = ffprobe_av(dest_mp4)

        # Compute exact join timestamps in fresh assembled mp4 from manifest / report
        report = asm.get("qc_report") or {}
        media = report.get("media") or []
        ats = []
        t = 0.0
        for m in media[:-1]:
            sn = m.get("trim_snapped") or {}
            if sn.get("end_frame") is not None and sn.get("start_frame") is not None:
                dur = (sn["end_frame"] - sn["start_frame"]) / 24.0
            else:
                dur = float((m.get("trim") or {}).get("end_sec", m["duration_sec"])) - float((m.get("trim") or {}).get("start_sec", 0.0))
            t += dur
            ats.append(round(t, 4))
        jq_preview = None
        if ats:
            cmd = ["/mnt/c/ai_tools/agent/h3-join-qc", "--preview", str(dest_mp4)]
            for x in ats:
                cmd += ["--at", f"{x:.4f}"]
            cmd += ["--project", PROJECT_ID, "--json"]
            jq_preview = json.loads(subprocess.check_output(cmd, text=True, env=QC_ENV).strip().splitlines()[-1])

        out_summary = {
            "episode_id": ep_id,
            "seed": args.seed,
            "renders_used": renders_used,
            "render_cap": RENDER_CAP,
            "headroom_before": headroom,
            "headroom_after": check_headroom(),
            "clips": clip_results,
            "assembly_output_path": str(asm_path),
            "copied_preview_mp4": str(dest_mp4),
            "ffprobe_preview": ffp,
            "preview_join_timestamps": ats,
            "preview_join_qc": jq_preview,
        }
        EVID.joinpath("flow_fresh_render_verify.json").write_text(json.dumps(out_summary, indent=2, ensure_ascii=False))
    finally:
        if ep_id:
            try:
                cl.request("POST", f"/studio/episodes/{ep_id}/archive", {})
            except Exception as exc:
                print(f"[WARN] archive failed for {ep_id}: {exc}", flush=True)
        h3_test_flag.disarm()
        d_after = discord_count()
        print(f"[CLEANUP] ep={ep_id} archived, test flag cleared, discord_before={d_before} discord_after={d_after} delta={d_after - d_before}", flush=True)
    if discord_count() != d_before:
        print("[ERROR] Discord leak detected!", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
