#!/usr/bin/python3
"""H3-3c-2 Phase 2A+ Step 3: Render Showcase A (6 clips, camera moves) & Showcase B (5 clips, cross-scene transitions).
Hard render cap = 32 renders total across both episodes, full 5 CPU QC gates + Best-of-N auto-reroll, Discord delta = 0.
"""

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

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2_cam")
EVID = BASE_DIR / "evidence"
PREVIEWS = BASE_DIR / "previews"
EPISODES_JSON = EVID / "showcase_episodes.json"
STATE_JSONL = EVID / "showcase_state.jsonl"
BUDGET_JSON = EVID / "render_budget_cam.json"

RENDER_CAP = 32
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

CHAR_META = {
    "s1": {"character_id": "luca", "label": "Luca", "slot": 1},
    "s2": {"character_id": "alberto", "label": "Alberto", "slot": 2},
    "s3": {"character_id": "marta_test", "label": "Marta", "slot": 3},
}

SCENE_CONT = {
    "harbor_test": ("Late afternoon coastal sunlight holds across the stone harbor quay.", "Gentle harbor waves and seagulls by the quay."),
    "kitchen_night_test": ("Warm golden pendant kitchen lamp illuminates the wooden table at night.", "Quiet cozy kitchen ambience with soft evening crickets outside."),
}

SHOWCASE_A_CLIPS = [
    {
        "scene_id": "harbor_test", "role": "START", "speaker": "s2",
        "present": ["s1", "s2"],
        "shot_size": "wide", "camera_angle": "eye_level", "camera_movement": "push_in",
        "camera": "Wide shot, the camera pushes in slowly toward Luca and Alberto on the stone pier.",
        "actions": "Alberto waves warmly in greeting as Luca stands beside him along the harbor breakwater.",
        "text": "Look at the tide rolling in along the breakwater today!",
        "blocking": [("s2", "left", "left"), ("s1", "right", "right")],
    },
    {
        "scene_id": "harbor_test", "role": "SPEAKER_FIX", "speaker": "s1",
        "present": ["s1", "s2"],
        "shot_size": "medium", "camera_angle": "eye_level", "camera_movement": "tracking",
        "camera": "Medium shot, the camera pans right in a smooth tracking shot following Luca.",
        "actions": "Luca walks forward two steps toward the stone edge and points across the sparkling bay.",
        "text": "Look out past those rocks where the green buoy is drifting.",
        "blocking": [("s1", "right", "center"), ("s2", "left", "left")],
    },
    {
        "scene_id": "harbor_test", "role": "SPEAKER_FIX", "speaker": "s3",
        "present": ["s1", "s2", "s3"],
        "shot_size": "medium", "camera_angle": "eye_level", "camera_movement": "orbit_left",
        "camera": "Medium group shot, the camera performs an orbit left arc shot around all three.",
        "actions": "Marta enters naturally from the right carrying a woven basket, joining Luca and Alberto together on the quay.",
        "text": "Good afternoon, you two, what caught your eyes out on the bay?",
        "blocking": [("s2", "left", "left"), ("s1", "center", "center"), ("s3", "right", "right")],
    },
    {
        "scene_id": "harbor_test", "role": "SPEAKER_FIX", "speaker": "s1",
        "present": ["s1", "s2", "s3"],
        "shot_size": "close_up", "camera_angle": "eye_level", "camera_movement": "push_in",
        "camera": "Close-up shot framing Luca as the camera pushes in gently toward his face.",
        "actions": "Luca leans forward excitedly with bright eyes as Marta and Alberto listen beside him.",
        "text": "Marta, there is an old wooden lantern floating beside the pier!",
        "blocking": [("s2", "left", "left"), ("s1", "center", "center"), ("s3", "right", "right")],
    },
    {
        "scene_id": "harbor_test", "role": "SPEAKER_FIX", "speaker": "s2",
        "present": ["s1", "s2", "s3"],
        "shot_size": "medium", "camera_angle": "low_angle", "camera_movement": "tilt_up",
        "camera": "Low-angle medium shot looking upward at Alberto as the camera tilts up gently.",
        "actions": "Alberto lifts his chin proudly and gestures toward the open harbor with a warm smile.",
        "text": "A fishing boat probably dropped it before sunrise, let us check!",
        "blocking": [("s2", "left", "left"), ("s1", "center", "center"), ("s3", "right", "right")],
    },
    {
        "scene_id": "harbor_test", "role": "SPEAKER_FIX", "speaker": "s3",
        "present": ["s1", "s2", "s3"],
        "shot_size": "wide", "camera_angle": "eye_level", "camera_movement": "pull_out",
        "camera": "Wide shot, the camera pulls out smoothly to reveal all three on the stone harbor pier.",
        "actions": "Marta smiles calmly while holding her woven basket beside Alberto and Luca as the water shimmers.",
        "text": "Careful on those wet stones and come inside before supper tonight.",
        "blocking": [("s2", "left", "left"), ("s1", "center", "center"), ("s3", "right", "right")],
    },
]

SHOWCASE_B_CLIPS = [
    {
        "scene_id": "harbor_test", "role": "START", "speaker": "s1",
        "present": ["s1", "s2"],
        "shot_size": "medium_wide", "camera_angle": "eye_level", "camera_movement": "gentle_handheld",
        "transition_style": "fade_black",
        "camera": "Medium wide shot with a subtle gentle handheld drift along the harbor quay.",
        "actions": "Luca stands beside Alberto watching the quiet golden bay before dusk settles.",
        "text": "Do you hear how quiet the harbor gets right before evening falls?",
        "blocking": [("s1", "left", "left"), ("s2", "right", "right")],
    },
    {
        "scene_id": "harbor_test", "role": "SPEAKER_FIX", "speaker": "s2",
        "present": ["s1", "s2"],
        "shot_size": "medium", "camera_angle": "eye_level", "camera_movement": "pull_out",
        "camera": "Medium shot, the camera pulls out slowly as harbor dusk lingers.",
        "actions": "Alberto tucks his hands into his pockets and glances toward the town lights calmly.",
        "text": "Yes, and Marta will have the warm kitchen lamp lit for us now.",
        "blocking": [("s1", "left", "left"), ("s2", "right", "right")],
    },
    {
        "scene_id": "kitchen_night_test", "role": "START", "speaker": "s3",
        "present": ["s3", "s1", "s2"],
        "shot_size": "wide", "camera_angle": "eye_level", "camera_movement": "push_in",
        "transition_style": "fade_black",
        "camera": "Wide establishing shot inside the kitchen at night, the camera pushes in calmly.",
        "actions": "Marta rests her hands calmly on the warm wooden kitchen table beside Luca and Alberto before speaking.",
        "text": "Welcome home, boys, sit down while the soup is still steaming hot.",
        "blocking": [("s3", "center", "center"), ("s1", "left", "left"), ("s2", "right", "right")],
    },
    {
        "scene_id": "kitchen_night_test", "role": "SPEAKER_FIX", "speaker": "s1",
        "present": ["s3", "s1", "s2"],
        "shot_size": "over_the_shoulder", "camera_angle": "over_the_shoulder", "camera_movement": "push_in",
        "camera": "Over-the-shoulder shot past Marta pushing in smoothly toward Luca by the kitchen table.",
        "actions": "Luca steps closer to the wooden table under the warm pendant lamp with an eager nod.",
        "text": "Thanks, Marta, that wooden lantern down by the pier glowed like gold.",
        "blocking": [("s3", "center", "center"), ("s1", "left", "center"), ("s2", "right", "right")],
    },
    {
        "scene_id": "kitchen_night_test", "role": "SPEAKER_FIX", "speaker": "s2",
        "present": ["s3", "s1", "s2"],
        "shot_size": "medium_close_up", "camera_angle": "eye_level", "camera_movement": "orbit_right",
        "camera": "Medium close-up shot, the camera arcs orbiting right gently around Alberto at the table.",
        "actions": "Alberto leans against his chair grinning happily with Marta and Luca in the warm kitchen glow.",
        "text": "Tomorrow morning we will take the skiff out past the cove early.",
        "blocking": [("s3", "center", "center"), ("s1", "center", "center"), ("s2", "right", "right")],
    },
]


class ApiClient:
    def request(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 360) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with OPENER.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {exc.read().decode('utf-8', errors='replace')}") from exc


def discord_ext_count() -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return int(db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0])
    finally:
        db.close()


def check_safety(cl: ApiClient) -> dict[str, Any]:
    health = cl.request("GET", "/health")
    if health.get("status") != "ok":
        raise RuntimeError(f"Unhealthy h3-studio: {health}")
    avail_kb = 0
    for ln in Path("/proc/meminfo").read_text().splitlines():
        if ln.startswith("MemAvailable:"):
            avail_kb = int(ln.split()[1])
            break
    avail_gib = round(avail_kb / (1024 * 1024), 2)
    dmesg = subprocess.run(["dmesg", "-T"], capture_output=True, text=True, check=False)
    oom = sum(1 for ln in dmesg.stdout.splitlines() if "Out of memory" in ln)
    if avail_gib < 18.0:
        raise RuntimeError(f"Low memory safety trip: MemAvailable={avail_gib} GiB < 18.0 GiB")
    if oom > 0:
        raise RuntimeError(f"Kernel OOM detected: count={oom}")
    return {"health": health.get("status"), "mem_available_gib": avail_gib, "oom_count": oom}


def db_renders_count(ep_ids: list[str]) -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        total = 0
        for eid in ep_ids:
            r = db.execute(
                "select count(*) from candidates ca join clips cl on cl.id=ca.clip_id "
                "where cl.episode_id=? and ca.rendered_at is not null",
                (eid.replace("-", ""),),
            ).fetchone()[0]
            total += int(r or 0)
        return total
    finally:
        db.close()


def db_episode_snapshot(ep_id: str) -> dict[int, dict[str, Any]]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        rows = db.execute(
            "select cl.clip_index, cl.id, cl.status, cl.canonical_candidate_id, cl.scene_id "
            "from clips cl where cl.episode_id=? order by cl.clip_index",
            (ep_id.replace("-", ""),),
        ).fetchall()
        out = {}
        for idx, cid, status, can_id, sc_id in rows:
            out[int(idx)] = {
                "clip_index": int(idx),
                "clip_id": f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}",
                "status": status,
                "canonical_candidate_id": f"{can_id[:8]}-{can_id[8:12]}-{can_id[12:16]}-{can_id[16:20]}-{can_id[20:]}" if can_id else None,
                "scene_uuid": f"{sc_id[:8]}-{sc_id[8:12]}-{sc_id[12:16]}-{sc_id[16:20]}-{sc_id[20:]}" if sc_id else None,
            }
        return out
    finally:
        db.close()


def db_clip_candidates(clip_id: str) -> list[dict[str, Any]]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        rows = db.execute(
            "select id, status, candidate_number from candidates where clip_id=? order by candidate_number",
            (clip_id.replace("-", ""),),
        ).fetchall()
        return [
            {
                "id": f"{r[0][:8]}-{r[0][8:12]}-{r[0][12:16]}-{r[0][16:20]}-{r[0][20:]}",
                "status": r[1],
                "candidate_number": int(r[2]),
            }
            for r in rows
        ]
    finally:
        db.close()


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


def fetch_dialogue_cer(cid: str) -> dict[str, Any]:
    out = subprocess.check_output(
        ["/mnt/c/ai_tools/agent/h3-dialogue-qc", cid, "--json"],
        text=True, env=QC_ENV, timeout=900,
    ).strip()
    arr = json.loads(out)
    return arr[0] if isinstance(arr, list) else arr


def run_single_qc(cid: str) -> dict[str, Any]:
    done = subprocess.run(
        ["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid],
        capture_output=True, text=True, check=True, timeout=1800, env=QC_ENV,
    )
    lines = [ln for ln in done.stdout.strip().splitlines() if ln.strip().startswith("{")]
    res = json.loads(lines[-1])["history"][-1]
    dlg = fetch_dialogue_cer(cid)
    res["cer"] = dlg.get("cer") if res.get("cer") is None else res.get("cer")
    res["extra_chars"] = dlg.get("extra_chars") if res.get("extra_chars") is None else res.get("extra_chars")
    return res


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


def append_state(rec: dict[str, Any]) -> None:
    EVID.mkdir(parents=True, exist_ok=True)
    with STATE_JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**rec, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}, ensure_ascii=False) + "\n")


def load_logged(clip_id: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not STATE_JSONL.is_file():
        return out
    for ln in STATE_JSONL.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        r = json.loads(ln)
        if r.get("clip_id") == clip_id and isinstance(r.get("qc"), dict):
            out[r["qc"]["candidate_id"]] = r["qc"]
    return out


def make_clip_spec(label: str, cidx: int, item: dict[str, Any]) -> dict[str, Any]:
    sc = item["scene_id"]
    cont, amb = SCENE_CONT[sc]
    spk = item["speaker"]
    present = item["present"]
    char_states = {}
    for sk in present:
        cm = CHAR_META[sk]
        is_spk = sk == spk
        char_states[cm["character_id"]] = {
            "subject_index": cm["slot"],
            "character_label": cm["label"],
            "motion_state": "expressive engagement" if is_spk else "listening attentively",
            "speech_state": "silent at clip boundary",
            "mouth_state": "closed at clip boundary",
        }
    ending = f"All present subjects settle calmly in natural continuity inside {sc}."
    spec: dict[str, Any] = {
        "purpose": f"H3-3c-2 Cam {label} clip {cidx} ({item['shot_size']}+{item['camera_movement']})",
        "story_intent": f"Showcase cinematic camera grammar ({item['shot_size']} / {item['camera_angle']} / {item['camera_movement']}).",
        "style": "Warm, cinematic, stylized 3D feature-animation look.",
        "continuity": cont,
        "camera": item["camera"],
        "shot_size": item["shot_size"],
        "camera_angle": item["camera_angle"],
        "camera_movement": item["camera_movement"],
        "actions": item["actions"],
        "audio": amb,
        "ending_state": ending,
        "planned_ending_state": {
            "description": ending,
            "character_states": char_states,
            "environment_state": {
                "scene_continuity_mode": "NEW_SCENE" if item["role"] == "START" else "SAME_SCENE",
                "source": "SCENE_BEAT_AUTHORITY",
            },
            "camera_state": {"description": item["camera"]},
            "story_state": {"purpose": f"showcase-{label}-c{cidx}", "expected_ending": ending},
            "continuity_notes": cont,
            "speaker_boundary": {
                "first_speaker": spk, "last_speaker": spk,
                "active_speaker_at_boundary": None,
                "silent_tail_seconds": 0.4,
                "all_mouths_closed_at_boundary": True,
            },
        },
        "bindings": [
            {
                "speaker_key": sk,
                "subject_index": CHAR_META[sk]["slot"],
                "character_label": CHAR_META[sk]["label"],
                "picture_slot_indexes": [CHAR_META[sk]["slot"]],
                "audio_slot_index": CHAR_META[sk]["slot"],
            }
            for sk in ("s1", "s2", "s3")
        ],
        "present_subject_keys": present,
        "dialogue_turns": [{"order": 1, "speaker_key": spk, "text": item["text"]}],
        "intentional_vocal_events": [],
        "clip_mode": "ACTION",
        "first_speaker": spk,
        "last_speaker": spk,
        "silent_tail_seconds": 0.4,
        "scene_id": sc,
        "blocking": [{"speaker_key": sk, "start": st, "end": en} for sk, st, en in item["blocking"]],
    }
    if item.get("transition_style"):
        spec["transition_style"] = item["transition_style"]
    return spec


def setup_showcase_episode(cl: ApiClient, title: str, clip_defs: list[dict[str, Any]], tag: str) -> dict[str, Any]:
    ep = cl.request("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
        "title": title, "target_runtime_sec": 45,
        "bible": {"title": title, "target_runtime_sec": 45},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    ep_id = ep["id"]
    first_scene = clip_defs[0]["scene_id"]
    cl.request("PUT", f"/episodes/{ep_id}/prompt-compiler", {
        "prompt_compiler": "v3",
        "default_scene_id": first_scene,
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
        "expected_revision": st["revision"], "idempotency_key": f"act-{tag}-{ep_id[:8]}",
        "title": "Act 1", "target_runtime_sec": 45,
    })
    act_id = act_st["acts"][0]["id"]

    # Group contiguous scene runs into Scenes -> 1 Beat per Scene
    scene_runs: list[tuple[str, list[tuple[int, dict[str, Any]]]]] = []
    for cidx, item in enumerate(clip_defs, 1):
        sc = item["scene_id"]
        if scene_runs and scene_runs[-1][0] == sc and item["role"] != "START":
            scene_runs[-1][1].append((cidx, item))
        else:
            scene_runs.append((sc, [(cidx, item)]))

    clip_meta: list[dict[str, Any]] = []
    for ridx, (sc_id_name, items) in enumerate(scene_runs, 1):
        st_now = cl.request("GET", f"/story/episodes/{ep_id}/structure")
        sc_st = cl.request("POST", f"/story/acts/{act_id}/scenes", {
            "expected_revision": st_now["revision"],
            "idempotency_key": f"sc-{tag}-{ridx}-{ep_id[:8]}",
            "title": sc_id_name, "location": sc_id_name,
            "target_runtime_sec": 30, "estimated_clip_budget": len(items) + 2,
            "transition": {"execution_transition": "NEW_SCENE_REESTABLISH"},
        })
        sc_uuid = sc_st["acts"][0]["scenes"][-1]["id"]
        bt_st = cl.request("POST", f"/story/scenes/{sc_uuid}/beats", {
            "expected_revision": sc_st["revision"],
            "idempotency_key": f"bt-{tag}-{ridx}-{ep_id[:8]}",
            "title": f"{sc_id_name} Beat",
            "min_clip_budget": 1, "target_clip_budget": len(items), "max_clip_budget": len(items) + 4,
            "speech_requirement": "REQUIRED",
        })
        beat_uuid = bt_st["acts"][0]["scenes"][-1]["beats"][0]["id"]
        for local_i, (cidx, item) in enumerate(items, 1):
            c_obj = cl.request("POST", f"/planning/episodes/{ep_id}/clips", {
                "beat_id": beat_uuid,
                "purpose": f"{tag} clip {cidx}",
            })
            clip_meta.append({
                "clip_index": cidx,
                "clip_id": c_obj["id"],
                "scene_uuid": sc_uuid,
                "is_beat_exit": (local_i == len(items)),
                "def": item,
            })
    return {"episode_id": ep_id, "clips": clip_meta}


def ffprobe_audit(path: Path) -> dict[str, Any]:
    st = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,nb_frames,duration,r_frame_rate,width,height", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout)["streams"]
    v = next(s for s in st if s["codec_type"] == "video")
    a = next(s for s in st if s["codec_type"] == "audio")
    fr = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time,pkt_pts_time", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout)["frames"]
    pts = [float(f.get("pkt_pts_time") or f.get("pts_time")) for f in fr]
    deltas_ms = [(pts[i] - pts[i - 1]) * 1000.0 for i in range(1, len(pts))]
    expected = 1000.0 / 24.0
    bad_deltas = [{"frame": i, "delta_ms": round(d, 3)} for i, d in enumerate(deltas_ms, 1) if abs(d - expected) > 5.0]
    black = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-vf", "blackdetect=d=0.10:pix_th=0.10", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    ).stderr.splitlines()
    black_events = [ln.strip() for ln in black if "blackdetect" in ln and "black_start" in ln]
    return {
        "frames": int(v["nb_frames"]),
        "v_dur_s": round(float(v["duration"]), 4),
        "a_dur_s": round(float(a["duration"]), 4),
        "av_diff_ms": round((float(v["duration"]) - float(a["duration"])) * 1000.0, 3),
        "max_frame_delta_err_ms": round(max((abs(d - expected) for d in deltas_ms), default=0.0), 3),
        "delta_gt_5ms_count": len(bad_deltas),
        "blackdetect_events": black_events,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=88401)
    args = parser.parse_args()

    EVID.mkdir(parents=True, exist_ok=True)
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    cl = ApiClient()
    d_before = discord_ext_count()

    if EPISODES_JSON.is_file():
        ep_info = json.loads(EPISODES_JSON.read_text(encoding="utf-8"))
    else:
        a_info = setup_showcase_episode(cl, "H3-3c-2 Cam Showcase A Camera Moves", SHOWCASE_A_CLIPS, "showA")
        b_info = setup_showcase_episode(cl, "H3-3c-2 Cam Showcase B Transitions", SHOWCASE_B_CLIPS, "showB")
        ep_info = {"showcase_a": a_info, "showcase_b": b_info}
        EPISODES_JSON.write_text(json.dumps(ep_info, indent=2))

    ep_ids = [ep_info["showcase_a"]["episode_id"], ep_info["showcase_b"]["episode_id"]]
    all_clip_ids = [c["clip_id"] for k in ("showcase_a", "showcase_b") for c in ep_info[k]["clips"]]
    h3_test_flag.arm(240, clip_ids=all_clip_ids, episode_ids=ep_ids, note="h3_3c2_cam_showcases")

    cases = [
        ("showcase_a", ep_info["showcase_a"], "Showcase_A_camera_moves.mp4"),
        ("showcase_b", ep_info["showcase_b"], "Showcase_B_transitions.mp4"),
    ]
    total_clips_all = len(all_clip_ids)
    seed_counter = args.seed
    summary_out: dict[str, Any] = {"episodes": {}}

    for label, info, out_mp4 in cases:
        ep_id = info["episode_id"]
        ep_clips = info["clips"]
        last_patched: dict[str, str] = {}
        ep_records: list[dict[str, Any]] = []

        for cm in ep_clips:
            cidx = cm["clip_index"]
            clip_id = cm["clip_id"]
            sc_uuid = cm["scene_uuid"]
            item = cm["def"]
            snap = db_episode_snapshot(ep_id)
            row = snap[cidx]

            if row["status"] in ("ACCEPTED", "APPROVED") and row["canonical_candidate_id"]:
                can_cid = row["canonical_candidate_id"]
                logged = load_logged(clip_id)
                h_list = sorted(logged.values(), key=lambda x: int(x.get("attempt", 0)))
                ts = fetch_trim_state(can_cid)
                join_single = None
                if item["role"] != "START":
                    jq = subprocess.check_output(["/mnt/c/ai_tools/agent/h3-join-qc", can_cid, "--json"], text=True, env=QC_ENV).strip().splitlines()[-1]
                    join_single = json.loads(jq)
                ep_records.append({
                    "clip_index": cidx, "clip_id": clip_id, "def": item,
                    "final_candidate_id": can_cid, "attempts": len(h_list) or 1,
                    "rerolls": max(0, (len(h_list) or 1) - 1),
                    "first_attempt_qc": h_list[0] if h_list else None,
                    "final_qc": h_list[-1] if h_list else None,
                    "trim_state": ts, "join_qc_single": join_single,
                })
                seed_counter += 10
                print(f"[RESUME {label} #{cidx}] cand={can_cid}", flush=True)
                continue

            safety = check_safety(cl)
            desired_tr = "NEW_SCENE_REESTABLISH" if item["role"] == "START" else "SAME_SCENE_CONTINUATION"
            if last_patched.get(sc_uuid) != desired_tr:
                st = cl.request("GET", f"/story/episodes/{ep_id}/structure")
                cl.request("PATCH", f"/story/scenes/{sc_uuid}", {
                    "expected_revision": st["revision"],
                    "idempotency_key": f"tr-{ep_id[:8]}-{cidx}-{desired_tr[:4]}",
                    "transition": {"execution_transition": desired_tr},
                })
                last_patched[sc_uuid] = desired_tr

            spec = make_clip_spec(label, cidx, item)
            existing = db_clip_candidates(clip_id)
            logged = load_logged(clip_id)
            history: list[dict[str, Any]] = []
            if existing:
                for ex in existing[:-1]:
                    if ex["id"] in logged:
                        history.append(logged[ex["id"]])
                cid = existing[-1]["id"]
                attempt = len(history)
            else:
                prep = cl.request("POST", "/planning/prepare-candidate", {
                    "clip_id": clip_id, "spec": spec, "seed": seed_counter,
                    "output_prefix": "backend-owned", "latent_prefix": "backend-owned",
                })
                cid = prep["candidate_id"]
                attempt = 0
            seed_counter += 10

            det0 = cl.request("GET", f"/review/candidates/{cid}/detail")
            wf_meta = (det0.get("workflow_snapshot") or {}).get("metadata") or {}
            actual_role = wf_meta.get("workflow_role") or wf_meta.get("workflow_mode")
            expected_role = item["role"]
            role_ok = (actual_role == expected_role) or (
                expected_role == "SPEAKER_FIX" and wf_meta.get("workflow_mode") == "CONTINUE" and det0.get("video_context") == 5
            )
            if not role_ok:
                raise RuntimeError(f"{label} #{cidx} role mismatch: got {actual_role} (ctx={det0.get('video_context')}) != {expected_role}")

            while True:
                safety = check_safety(cl)
                cur_det = cl.request("GET", f"/review/candidates/{cid}/detail")
                if cur_det["status"] == "PREPARED":
                    renders_now = db_renders_count(ep_ids)
                    if renders_now >= RENDER_CAP:
                        raise RuntimeError(f"Hard render cap {RENDER_CAP} reached at {label} #{cidx}")
                    wait_queue_idle(cl)
                    cl.request("POST", f"/planning/candidates/{cid}/submit", {})
                    poll_candidate(cl, cid)
                elif cur_det["status"] in ("QUEUED", "GENERATING"):
                    poll_candidate(cl, cid)
                qc_res = logged.get(cid) or run_single_qc(cid)
                qc_res["attempt"] = attempt
                if all(h.get("candidate_id") != cid for h in history):
                    history.append(qc_res)
                    append_state({"episode": label, "clip_index": cidx, "clip_id": clip_id, "attempt": attempt, "qc": qc_res, "safety": safety})

                s_a = db_episode_snapshot(ep_ids[0])
                s_b = db_episode_snapshot(ep_ids[1])
                approved_now = sum(1 for v in s_a.values() if v["status"] in ("ACCEPTED", "APPROVED")) + sum(1 for v in s_b.values() if v["status"] in ("ACCEPTED", "APPROVED"))
                unapproved_after_this = total_clips_all - (approved_now + 1)
                renders_after = db_renders_count(ep_ids)
                spare = RENDER_CAP - renders_after - unapproved_after_this

                BUDGET_JSON.write_text(json.dumps({
                    "renders_used": renders_after, "render_cap": RENDER_CAP,
                    "approved_plus_current": approved_now + 1, "unapproved_remaining": unapproved_after_this,
                    "spare_reroll_budget": spare, "current": f"{label}#{cidx}_att{attempt}",
                }, indent=2))

                if not qc_res["fail"] or spare <= 0 or attempt >= 2 or renders_after >= RENDER_CAP:
                    break
                if qc_res["status"] != "FAILED":
                    cl.request("POST", f"/review/candidates/{cid}/reject", {"reason": "QC FAIL: " + ", ".join(qc_res["fail"])})
                wait_queue_idle(cl)
                cid = cl.request("POST", f"/review/candidates/{cid}/reroll", {})["candidate_id"]
                attempt += 1

            best = max(history, key=ar.score_attempt)
            if best["candidate_id"] != cid:
                cl.request("POST", f"/review/candidates/{best['candidate_id']}/select-for-review", {
                    "review_notes": f"Best-of-N auto-selected attempt {best['attempt']}"
                })
                cid = best["candidate_id"]

            cl.request("PATCH", f"/planning/clips/{clip_id}", {"expected_first_speaker": item["speaker"], "expected_last_speaker": item["speaker"]})
            draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
            cl.request("POST", f"/review/candidates/{cid}/approve", {
                "actual_ending_state": draft["proposed_actual_ending_state"],
                "actual_first_speaker": item["speaker"],
                "actual_last_speaker": item["speaker"],
                "checklist": {k: True for k in draft["checklist"]},
                "ending_confirmation": "MATCHES_PLANNED",
                "confirmed_event_ids": [],
                "exit_condition_met": bool(cm["is_beat_exit"]),
                "confirmed_memory_deltas": [],
                "confirmed_memory_proposal_ids": [],
            })

            ts = fetch_trim_state(cid)
            join_single = None
            if item["role"] != "START":
                jq = subprocess.check_output(["/mnt/c/ai_tools/agent/h3-join-qc", cid, "--json"], text=True, env=QC_ENV).strip().splitlines()[-1]
                join_single = json.loads(jq)

            ep_records.append({
                "clip_index": cidx, "clip_id": clip_id, "def": item,
                "workflow_role": actual_role, "video_context": det0.get("video_context"),
                "final_candidate_id": cid, "attempts": len(history), "rerolls": len(history) - 1,
                "first_attempt_qc": history[0], "final_qc": best,
                "trim_state": ts, "join_qc_single": join_single,
            })
            append_state({"episode": label, "clip_index": cidx, "event": "APPROVED", "final_candidate_id": cid})
            print(
                f"[{label.upper()} #{cidx}/{len(ep_clips)}] att={len(history)} role={actual_role}/{det0.get('video_context')} "
                f"cam={item['shot_size']}+{item['camera_movement']} cer={best.get('cer')} txt={best.get('text')} "
                f"v={best.get('voice')} m={best.get('mouth')} j={join_single['join_verdict'] if join_single else 'START'} "
                f"renders={db_renders_count(ep_ids)}/{RENDER_CAP}",
                flush=True,
            )

        check_safety(cl)
        asm = cl.request("POST", f"/review/episodes/{ep_id}/assembly/preview", {}, timeout=600)
        asm_path = Path(asm["output_path"])
        dest_mp4 = PREVIEWS / out_mp4
        shutil.copy2(asm_path, dest_mp4)
        ffp = ffprobe_audit(dest_mp4)

        report = asm.get("qc_report") or {}
        media = report.get("media") or []
        same_scene_ats: list[float] = []
        same_scene_specs: list[dict[str, Any]] = []
        cross_scene_transitions: list[dict[str, Any]] = []

        t = 0.0
        for i, m in enumerate(media[:-1]):
            sn = m.get("trim_snapped") or {}
            nf = (sn["end_frame"] - sn["start_frame"]) if sn.get("end_frame") is not None else round((m.get("trim", {}).get("end_sec", m["duration_sec"]) - m.get("trim", {}).get("start_sec", 0.0)) * 24)
            t += nf / 24.0
            nxt = media[i + 1]
            if nxt.get("transition_from_prev") == "fade_black":
                pause_f = int(nxt.get("fade_black_pause_frames") or 4)
                cross_scene_transitions.append({
                    "from_clip": i + 1, "to_clip": i + 2,
                    "style": "fade_black",
                    "fade_out_at_sec": round(t, 4),
                    "prev_tail_linger_sec": m.get("cross_scene_tail_linger_sec"),
                    "pause_frames": pause_f,
                    "next_entry_buffer_sec": nxt.get("cross_scene_entry_buffer_sec"),
                    "next_speech_in": (nxt.get("speech") or {}).get("in"),
                    "next_trim_start_sec": (nxt.get("trim") or {}).get("start_sec"),
                })
                t += pause_f / 24.0
            elif nxt.get("transition_from_prev") == "dissolve":
                d_f = int(nxt.get("dissolve_overlap_frames") or 8)
                cross_scene_transitions.append({"from_clip": i + 1, "to_clip": i + 2, "style": "dissolve", "overlap_frames": d_f})
                t -= d_f / 24.0
            elif ep_clips[i + 1]["def"]["role"] != "START":
                same_scene_ats.append(round(t, 4))
                same_scene_specs.append({
                    "prev_spec": make_clip_spec(label, i + 1, ep_clips[i]["def"]),
                    "next_spec": make_clip_spec(label, i + 2, ep_clips[i + 1]["def"]),
                })

        jq_preview = None
        if same_scene_ats:
            specs_file = EVID / f"{label}_preview_specs.json"
            specs_file.write_text(json.dumps(same_scene_specs, indent=2))
            cmd = ["/mnt/c/ai_tools/agent/h3-join-qc", "--preview", str(dest_mp4), "--specs-json", str(specs_file)]
            for x in same_scene_ats:
                cmd += ["--at", f"{x:.4f}"]
            cmd += ["--project", PROJECT_ID, "--json"]
            jq_preview = json.loads(subprocess.check_output(cmd, text=True, env=QC_ENV).strip().splitlines()[-1])

        summary_out["episodes"][label] = {
            "episode_id": ep_id,
            "preview_mp4": str(dest_mp4),
            "assembly_output_path": str(asm_path),
            "assembly_passed": report.get("passed"),
            "ffprobe_audit": ffp,
            "same_scene_join_timestamps": same_scene_ats,
            "preview_same_scene_join_qc": jq_preview,
            "cross_scene_transitions": cross_scene_transitions,
            "media_trims": [
                {
                    "clip_index": m["clip_index"],
                    "trim": m.get("trim"),
                    "trim_snapped": m.get("trim_snapped"),
                    "cross_scene_tail_linger_sec": m.get("cross_scene_tail_linger_sec"),
                    "cross_scene_entry_buffer_sec": m.get("cross_scene_entry_buffer_sec"),
                    "transition_from_prev": m.get("transition_from_prev"),
                    "speech": m.get("speech"),
                }
                for m in media
            ],
            "clips": ep_records,
        }
        print(
            f"[ASSEMBLED {label.upper()}] {dest_mp4} | frames={ffp['frames']} av_diff={ffp['av_diff_ms']}ms "
            f"gt5ms={ffp['delta_gt_5ms_count']} black={len(ffp['blackdetect_events'])} "
            f"join_verdict={jq_preview['join_verdict'] if jq_preview else 'n/a'}",
            flush=True,
        )

    for label, info, _ in cases:
        cl.request("POST", f"/studio/episodes/{info['episode_id']}/archive", {})
    h3_test_flag.disarm()
    d_after = discord_ext_count()
    summary_out.update({
        "renders_used_total": db_renders_count(ep_ids),
        "render_cap": RENDER_CAP,
        "discord_before": d_before,
        "discord_after": d_after,
        "discord_delta": d_after - d_before,
    })
    EVID.joinpath("showcase_summary.json").write_text(json.dumps(summary_out, indent=2, ensure_ascii=False))
    print(f"[ALL DONE] renders={summary_out['renders_used_total']}/{RENDER_CAP} discord_delta={summary_out['discord_delta']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
