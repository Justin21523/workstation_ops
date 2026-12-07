#!/usr/bin/python3
"""H3-3c-2 Stage 2B Step 3: Resumable 6-minute (>=360s) E2E-3 generation across 95 planned clips.

Safety & budgets:
- Hard render cap = 160 renders total (base renders + Best-of-N rerolls)
- Tapered reroll budget: max 2 rerolls when spare > 20, max 1 when 5 < spare <= 20, 0 when spare <= 5
- MemAvailable >= 20.0 GiB & kernel oom_count == 0 before each submission
- ComfyUI /free between fl2va (empty_plate) and ref2va (cast) switches
- Renews h3_test_flag (180 min TTL) before each clip so notifications stay suppressed (discord_delta == 0)
- Runs all 5 CPU QC gates with CUDA_VISIBLE_DEVICES="" via h3-qc-autoreroll
"""

from __future__ import annotations

import argparse
import collections
import importlib.machinery
import importlib.util
import json
import os
import re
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
COMFY_FREE = "http://127.0.0.1:8188/free"
DB_PATH = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2_final")
EVID = BASE_DIR / "evidence"
PREVIEWS = BASE_DIR / "previews"
EP_JSON = EVID / "e2e3_episode.json"
INGEST_JSON = EVID / "e2e3_live_ingest.json"
PLATES_JSON = EVID / "empty_plates.json"
STATE_JSONL = EVID / "e2e3_state.jsonl"
BUDGET_JSON = EVID / "render_budget.json"
SUMMARY_JSON = EVID / "e2e3_summary.json"

RENDER_CAP = 160
QC_ENV = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

CHAR_META = {
    "s1": {"character_id": "luca", "label": "Luca", "slot": 1},
    "s2": {"character_id": "alberto", "label": "Alberto", "slot": 2},
    "s3": {"character_id": "marta_test", "label": "Marta", "slot": 3},
}

BASE_BLOCKING = {
    "s1": "left",
    "s2": "right",
    "s3": "center",
}


class ApiClient:
    def request(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 360) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with OPENER.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"HTTP {exc.code} {method} {path}: {exc.read().decode('utf-8', errors='replace')}") from exc


def comfy_free() -> None:
    req = urllib.request.Request(
        COMFY_FREE,
        data=json.dumps({"unload_models": True, "free_memory": True}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with OPENER.open(req, timeout=30) as resp:
            resp.read()
        print("[COMFY] /free invoked", flush=True)
    except Exception as exc:
        print(f"[COMFY WARN] /free failed: {exc}", flush=True)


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
    if avail_gib < 20.0:
        raise RuntimeError(f"Low memory safety trip: MemAvailable={avail_gib} GiB < 20.0 GiB")
    if oom > 0:
        raise RuntimeError(f"Kernel OOM detected: count={oom}")
    return {"health": health.get("status"), "mem_available_gib": avail_gib, "oom_count": oom}


def db_renders_count(ep_id: str) -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        r = db.execute(
            "select count(*) from candidates ca join clips cl on cl.id=ca.clip_id "
            "where cl.episode_id=? and ca.rendered_at is not null",
            (ep_id.replace("-", ""),),
        ).fetchone()[0]
        return int(r or 0)
    finally:
        db.close()


def db_episode_snapshot(ep_id: str) -> dict[int, dict[str, Any]]:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=15)
    try:
        rows = db.execute(
            "select cl.clip_index, cl.id, cl.beat_id, cl.scene_id, cl.status, cl.canonical_candidate_id "
            "from clips cl where cl.episode_id=? order by cl.clip_index",
            (ep_id.replace("-", ""),),
        ).fetchall()
        out = {}
        for idx, cid, bid, scid, status, can_id in rows:
            out[int(idx)] = {
                "clip_index": int(idx),
                "clip_id": f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}",
                "beat_uuid": f"{bid[:8]}-{bid[8:12]}-{bid[12:16]}-{bid[16:20]}-{bid[20:]}" if bid else None,
                "scene_uuid": f"{scid[:8]}-{scid[8:12]}-{scid[12:16]}-{scid[16:20]}-{scid[20:]}" if scid else None,
                "status": status,
                "canonical_candidate_id": f"{can_id[:8]}-{can_id[8:12]}-{can_id[12:16]}-{can_id[16:20]}-{can_id[20:]}" if can_id else None,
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


def wait_queue_idle(cl: ApiClient, timeout_s: int = 300) -> None:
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
        time.sleep(4)
    raise TimeoutError(f"Candidate {cid} timed out")


def fetch_dialogue_cer(cid: str) -> dict[str, Any]:
    out = subprocess.check_output(
        ["/mnt/c/ai_tools/agent/h3-dialogue-qc", cid, "--json"],
        text=True, env=QC_ENV, timeout=900,
    ).strip()
    arr = json.loads(out)
    return arr[0] if isinstance(arr, list) else arr


def run_single_qc(cid: str, is_empty: bool) -> dict[str, Any]:
    done = subprocess.run(
        ["/mnt/c/ai_tools/agent/h3-qc-autoreroll", cid],
        capture_output=True, text=True, check=True, timeout=1800, env=QC_ENV,
    )
    lines = [ln for ln in done.stdout.strip().splitlines() if ln.strip().startswith("{")]
    res = json.loads(lines[-1])["history"][-1]
    if not is_empty:
        dlg = fetch_dialogue_cer(cid)
        if res.get("cer") is None:
            res["cer"] = dlg.get("cer")
        if res.get("extra_chars") is None:
            res["extra_chars"] = dlg.get("extra_chars")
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


def compute_cast_presence(clips: list[dict[str, Any]]) -> dict[int, list[str]]:
    """Ensure Act I & early Act II show 2-cast [s1, s2], and from Marta's arrival through Act III show 3-cast [s1, s2, s3]."""
    marta_arrived = False
    out: dict[int, list[str]] = {}
    for c in clips:
        idx = int(c["clip_index"])
        turns = c.get("dialogue_turns") or []
        vocals = c.get("intentional_vocal_events") or []
        if not turns and not vocals:
            out[idx] = []
            continue
        spk = c.get("speaker_key") or turns[0]["speaker_key"]
        if c["scene_id"] == "marta_farmhouse_kitchen_night" or spk == "s3":
            marta_arrived = True
        base = ["s1", "s2", "s3"] if marta_arrived else ["s1", "s2"]
        # Speaking character first so <Subject 1> matches speaker slot cleanly
        ordered = [spk] + [k for k in base if k != spk]
        out[idx] = ordered
    return out


def clean_actions_grammar(actions: str) -> str:
    s = str(actions or "").strip()
    s = re.sub(r"\b(Luca|Alberto|Marta) hold natural", r"\1 holds natural", s)
    return s


def make_e2e3_clip_spec(
    item: dict[str, Any],
    present: list[str],
    scenes_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    sc = item["scene_id"]
    sc_row = scenes_by_id.get(sc) or {}
    lighting = sc_row.get("lighting") or "Warm coastal cinematic light."
    amb = sc_row.get("ambience") or "Gentle coastal ambience."
    cont = f"{sc_row.get('location') or sc}: {lighting} remains consistent."

    turns = item.get("dialogue_turns") or []
    vocals = item.get("intentional_vocal_events") or []
    if sc != "marta_farmhouse_kitchen_night":
        cleaned_turns = []
        for t in turns:
            t_copy = dict(t)
            txt = str(t_copy.get("text") or "")
            txt = re.sub(r"\blast night\b", "yesterday", txt, flags=re.I)
            txt = re.sub(r"\bhalf the night\b", "until sunrise", txt, flags=re.I)
            t_copy["text"] = txt
            cleaned_turns.append(t_copy)
        turns = cleaned_turns
    is_empty = (not turns and not vocals)

    if is_empty:
        ending = f"Uninhabited {sc_row.get('location') or sc} holds still at rest."
        return {
            "purpose": f"Empty establishing shot for {sc}.",
            "story_intent": f"Establish quiet uninhabited setting of {sc} before cast arrival.",
            "style": "Warm, cinematic, stylized 3D feature-animation look.",
            "continuity": cont,
            "camera": item.get("camera") or "Wide establishing shot, static framing.",
            "shot_size": item.get("shot_size") or "wide",
            "camera_angle": item.get("camera_angle") or "eye_level",
            "camera_movement": item.get("camera_movement") or "static",
            "transition_style": item.get("transition_style") or "fade_black",
            "actions": clean_actions_grammar(item.get("actions") or f"Soft light rests steadily across uninhabited {sc}."),
            "audio": amb,
            "ending_state": ending,
            "planned_ending_state": {
                "description": ending,
                "character_states": {},
                "environment_state": {"scene_continuity_mode": "NEW_SCENE", "source": "SCENE_BEAT_AUTHORITY"},
            },
            "bindings": [
                {
                    "entity_key": "luca",
                    "subject_key": "luca",
                    "speaker_key": "s1",
                    "subject_index": 1,
                    "character_label": "Luca",
                    "picture_slot_indexes": [1],
                    "audio_slot_index": 1,
                }
            ],
            "present_subject_keys": [],
            "dialogue_turns": [],
            "intentional_vocal_events": [],
            "clip_mode": "ACTION",
            "first_speaker": None,
            "last_speaker": None,
            "silent_tail_seconds": 0.4,
            "scene_id": sc,
            "blocking": [],
        }

    spk = item.get("speaker_key") or turns[0]["speaker_key"]
    bindings = [
        {
            "entity_key": CHAR_META[sk]["character_id"],
            "subject_key": CHAR_META[sk]["character_id"],
            "character_label": CHAR_META[sk]["label"],
            "speaker_key": sk,
            "subject_index": CHAR_META[sk]["slot"],
            "picture_slot_indexes": [CHAR_META[sk]["slot"]],
            "audio_slot_index": CHAR_META[sk]["slot"],
        }
        for sk in ("s1", "s2", "s3")
    ]
    char_states = {}
    blocking = []
    for sk in present:
        cm = CHAR_META[sk]
        char_states[cm["character_id"]] = {
            "subject_index": cm["slot"],
            "character_label": cm["label"],
            "motion_state": "expressive engagement" if sk == spk else "listening attentively",
            "speech_state": "silent at clip boundary",
            "mouth_state": "closed at clip boundary",
        }
        pos = BASE_BLOCKING.get(sk, "center")
        blocking.append({"speaker_key": sk, "start": pos, "end": pos})

    ending = f"Present cast hold calm natural continuity inside {sc}."
    spec: dict[str, Any] = {
        "purpose": f"E2E-3 clip {item['clip_index']} ({item.get('shot_size')}+{item.get('camera_movement')})",
        "story_intent": "Advance dramatic 3-act coastal story with coherent camera grammar and speech.",
        "style": "Warm, cinematic, stylized 3D feature-animation look.",
        "continuity": cont,
        "camera": item.get("camera") or "Medium shot, eye level.",
        "shot_size": item.get("shot_size") or "medium",
        "camera_angle": item.get("camera_angle") or "eye_level",
        "camera_movement": item.get("camera_movement") or "push_in",
        "actions": clean_actions_grammar(item.get("actions") or f"{CHAR_META[spk]['label']} engages naturally."),
        "audio": amb,
        "ending_state": ending,
        "planned_ending_state": {
            "description": ending,
            "character_states": char_states,
            "environment_state": {
                "scene_continuity_mode": "NEW_SCENE" if item["workflow_role"] == "START" else "SAME_SCENE",
                "source": "SCENE_BEAT_AUTHORITY",
            },
        },
        "bindings": bindings,
        "present_subject_keys": present,
        "dialogue_turns": turns,
        "intentional_vocal_events": vocals,
        "clip_mode": "ACTION",
        "first_speaker": turns[0]["speaker_key"] if turns else spk,
        "last_speaker": turns[-1]["speaker_key"] if turns else spk,
        "silent_tail_seconds": 0.4,
        "scene_id": sc,
        "blocking": blocking,
    }
    if item.get("transition_style") and item["workflow_role"] == "START":
        spec["transition_style"] = item["transition_style"]
    elif item["workflow_role"] != "START":
        spec["transition_style"] = "hard_cut"
    return spec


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
    parser.add_argument("--seed", type=int, default=91400)
    parser.add_argument("--dry-check", action="store_true", help="Validate ClipSpecs for all 95 clips locally without rendering.")
    args = parser.parse_args()

    EVID.mkdir(parents=True, exist_ok=True)
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    cl = ApiClient()

    ep_meta = json.loads(EP_JSON.read_text(encoding="utf-8"))
    ep_id = ep_meta["live_episode_id"]
    ingest = json.loads(INGEST_JSON.read_text(encoding="utf-8"))["ingest"]
    clips_plan = ingest["clips"]

    reg = cl.request("GET", f"/projects/{PROJECT_ID}/prompt-registry")
    scenes_by_id = {s["scene_id"]: s for s in reg["scenes"]}
    presence_map = compute_cast_presence(clips_plan)

    if args.dry_check:
        from pydantic import TypeAdapter
        sys.path.insert(0, "/mnt/c/ai_projects/minimax-h3-comfyui/backend/src")
        from h3_studio.planning.schemas import ClipSpec
        for c in clips_plan:
            sp = make_e2e3_clip_spec(c, presence_map[int(c["clip_index"])], scenes_by_id)
            ClipSpec.model_validate(sp)
        print(
            f"[DRY-CHECK OK] clips={len(clips_plan)} present_dist={collections.Counter(tuple(presence_map[int(c['clip_index'])]) for c in clips_plan)}",
            flush=True,
        )
        return 0

    llm_active = subprocess.check_output(["systemctl", "--user", "is-active", "ai-llm-iq3s"], text=True).strip()
    if llm_active != "active":
        raise RuntimeError(f"Expected ai-llm-iq3s active before ComfyUI renders, got: {llm_active}")

    d_before = discord_ext_count()
    snap = db_episode_snapshot(ep_id)
    assert len(snap) == len(clips_plan), f"DB clip count {len(snap)} != planned {len(clips_plan)}"

    # Determine beat exits (last clip_index of each Beat)
    beat_max: dict[str, int] = {}
    for cidx, srow in snap.items():
        bu = srow["beat_uuid"]
        beat_max[bu] = max(beat_max.get(bu, 0), cidx)

    all_clip_ids = [snap[int(c["clip_index"])]["clip_id"] for c in clips_plan]
    h3_test_flag.arm(180, clip_ids=all_clip_ids, episode_ids=[ep_id], note="h3_3c2_2b_e2e3")

    last_patched: dict[str, str] = {}
    prev_is_empty: bool | None = None
    seed_counter = args.seed
    records: list[dict[str, Any]] = []
    total_clips = len(clips_plan)

    for c in clips_plan:
        cidx = int(c["clip_index"])
        srow = snap[cidx]
        clip_id = srow["clip_id"]
        sc_uuid = srow["scene_uuid"]
        is_beat_exit = (cidx == beat_max[srow["beat_uuid"]])
        present = presence_map[cidx]
        is_empty = (len(present) == 0)

        h3_test_flag.arm(180, clip_ids=all_clip_ids, episode_ids=[ep_id], note="h3_3c2_2b_e2e3")

        if srow["status"] in ("ACCEPTED", "APPROVED") and srow["canonical_candidate_id"]:
            can_cid = srow["canonical_candidate_id"]
            logged = load_logged(clip_id)
            h_list = sorted(logged.values(), key=lambda x: int(x.get("attempt", 0)))
            ts = fetch_trim_state(can_cid)
            join_single = None
            if c["workflow_role"] != "START":
                jq = subprocess.check_output(["/mnt/c/ai_tools/agent/h3-join-qc", can_cid, "--json"], text=True, env=QC_ENV).strip().splitlines()[-1]
                join_single = json.loads(jq)
            records.append({
                "clip_index": cidx, "clip_id": clip_id, "scene_id": c["scene_id"],
                "workflow_role": c["workflow_role"], "shot_size": c["shot_size"],
                "camera_angle": c["camera_angle"], "camera_movement": c["camera_movement"],
                "transition_style": c.get("transition_style"), "present": present,
                "is_empty": is_empty, "final_candidate_id": can_cid,
                "attempts": len(h_list) or 1, "rerolls": max(0, (len(h_list) or 1) - 1),
                "first_attempt_qc": h_list[0] if h_list else None,
                "final_qc": h_list[-1] if h_list else None,
                "trim_state": ts, "join_qc_single": join_single,
            })
            prev_is_empty = is_empty
            seed_counter += 10
            print(f"[RESUME #{cidx}/{total_clips}] cand={can_cid}", flush=True)
            continue

        safety = check_safety(cl)
        if prev_is_empty is None or prev_is_empty != is_empty:
            comfy_free()

        desired_tr = "NEW_SCENE_REESTABLISH" if c["workflow_role"] == "START" else "SAME_SCENE_CONTINUATION"
        if last_patched.get(sc_uuid) != desired_tr:
            st = cl.request("GET", f"/story/episodes/{ep_id}/structure")
            cl.request("PATCH", f"/story/scenes/{sc_uuid}", {
                "expected_revision": st["revision"],
                "idempotency_key": f"tr-e2e3-{cidx}-{desired_tr[:4]}",
                "transition": {"execution_transition": desired_tr},
            })
            last_patched[sc_uuid] = desired_tr

        spec = make_e2e3_clip_spec(c, present, scenes_by_id)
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
        expected_role = c["workflow_role"]
        role_ok = (actual_role == expected_role) or (
            expected_role == "SPEAKER_FIX" and wf_meta.get("workflow_mode") == "CONTINUE" and det0.get("video_context") == 5
        )
        if not role_ok:
            raise RuntimeError(f"Clip #{cidx} role mismatch: got {actual_role} (ctx={det0.get('video_context')}) != {expected_role}")
        if is_empty:
            v31_empty = (det0.get("quality_gate") or {}).get("v31", {}).get("empty_plate")
            if not v31_empty:
                raise RuntimeError(f"Clip #{cidx} expected empty_plate=True, got {det0.get('quality_gate')}")

        while True:
            safety = check_safety(cl)
            cur_det = cl.request("GET", f"/review/candidates/{cid}/detail")
            if cur_det["status"] == "PREPARED":
                renders_now = db_renders_count(ep_id)
                if renders_now >= RENDER_CAP:
                    raise RuntimeError(f"Hard render cap {RENDER_CAP} reached at clip #{cidx}")
                wait_queue_idle(cl)
                cl.request("POST", f"/planning/candidates/{cid}/submit", {})
                poll_candidate(cl, cid)
            elif cur_det["status"] in ("QUEUED", "GENERATING"):
                poll_candidate(cl, cid)

            qc_res = logged.get(cid) or run_single_qc(cid, is_empty=is_empty)
            qc_res["attempt"] = attempt
            if all(h.get("candidate_id") != cid for h in history):
                history.append(qc_res)
                append_state({"clip_index": cidx, "clip_id": clip_id, "attempt": attempt, "qc": qc_res, "safety": safety})

            snap_now = db_episode_snapshot(ep_id)
            approved_now = sum(1 for v in snap_now.values() if v["status"] in ("ACCEPTED", "APPROVED"))
            unapproved_after = total_clips - (approved_now + 1)
            renders_after = db_renders_count(ep_id)
            spare = RENDER_CAP - renders_after - unapproved_after
            max_reroll_allowed = 2 if spare > 20 else (1 if spare > 5 else 0)

            BUDGET_JSON.write_text(json.dumps({
                "renders_used": renders_after, "render_cap": RENDER_CAP,
                "approved_plus_current": approved_now + 1, "unapproved_remaining": unapproved_after,
                "spare_reroll_budget": spare, "max_reroll_allowed": max_reroll_allowed,
                "current": f"clip#{cidx}_att{attempt}",
            }, indent=2))

            if not qc_res["fail"] or spare <= 0 or attempt >= max_reroll_allowed or renders_after >= RENDER_CAP:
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

        spk_first = spec["first_speaker"]
        spk_last = spec["last_speaker"]
        cl.request("PATCH", f"/planning/clips/{clip_id}", {
            "expected_first_speaker": spk_first, "expected_last_speaker": spk_last
        })
        draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
        cl.request("POST", f"/review/candidates/{cid}/approve", {
            "actual_ending_state": draft["proposed_actual_ending_state"],
            "actual_first_speaker": spk_first,
            "actual_last_speaker": spk_last,
            "checklist": {k: True for k in draft["checklist"]},
            "ending_confirmation": "MATCHES_PLANNED",
            "confirmed_event_ids": [],
            "exit_condition_met": bool(is_beat_exit),
            "confirmed_memory_deltas": [],
            "confirmed_memory_proposal_ids": [],
        })

        ts = fetch_trim_state(cid)
        join_single = None
        if c["workflow_role"] != "START":
            jq = subprocess.check_output(["/mnt/c/ai_tools/agent/h3-join-qc", cid, "--json"], text=True, env=QC_ENV).strip().splitlines()[-1]
            join_single = json.loads(jq)

        records.append({
            "clip_index": cidx, "clip_id": clip_id, "scene_id": c["scene_id"],
            "workflow_role": actual_role, "video_context": det0.get("video_context"),
            "shot_size": spec["shot_size"], "camera_angle": spec["camera_angle"],
            "camera_movement": spec["camera_movement"], "transition_style": spec.get("transition_style"),
            "present": present, "is_empty": is_empty, "final_candidate_id": cid,
            "attempts": len(history), "rerolls": len(history) - 1,
            "first_attempt_qc": history[0], "final_qc": best,
            "trim_state": ts, "join_qc_single": join_single,
        })
        append_state({"clip_index": cidx, "event": "APPROVED", "final_candidate_id": cid})
        prev_is_empty = is_empty
        print(
            f"[#{cidx}/{total_clips}] att={len(history)} role={actual_role}/{det0.get('video_context')} "
            f"cast={len(present)} cam={spec['shot_size']}+{spec['camera_movement']} "
            f"cer={best.get('cer')} txt={best.get('text')} v={best.get('voice')} m={best.get('mouth')} "
            f"ppl={best.get('people')} j={join_single['join_verdict'] if join_single else 'START'} "
            f"renders={db_renders_count(ep_id)}/{RENDER_CAP} spare={spare}",
            flush=True,
        )

    # Assemble preview
    check_safety(cl)
    h3_test_flag.arm(120, clip_ids=all_clip_ids, episode_ids=[ep_id], note="h3_3c2_2b_e2e3_asm")
    asm = cl.request("POST", f"/review/episodes/{ep_id}/assembly/preview", {}, timeout=900)
    asm_path = Path(asm["output_path"])
    dest_mp4 = PREVIEWS / "E2E3_6min_preview.mp4"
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
                "from_clip": i + 1, "to_clip": i + 2, "style": "fade_black",
                "fade_out_at_sec": round(t, 4),
                "prev_tail_linger_sec": m.get("cross_scene_tail_linger_sec"),
                "pause_frames": pause_f,
                "next_entry_buffer_sec": nxt.get("cross_scene_entry_buffer_sec"),
                "next_speech_in": (nxt.get("speech") or {}).get("in"),
            })
            t += pause_f / 24.0
        elif nxt.get("transition_from_prev") == "dissolve":
            d_f = int(nxt.get("dissolve_overlap_frames") or 8)
            cross_scene_transitions.append({"from_clip": i + 1, "to_clip": i + 2, "style": "dissolve", "overlap_frames": d_f})
            t -= d_f / 24.0
        elif clips_plan[i + 1]["workflow_role"] != "START":
            same_scene_ats.append(round(t, 4))
            same_scene_specs.append({
                "prev_spec": make_e2e3_clip_spec(clips_plan[i], presence_map[i + 1], scenes_by_id),
                "next_spec": make_e2e3_clip_spec(clips_plan[i + 1], presence_map[i + 2], scenes_by_id),
            })

    jq_preview = None
    if same_scene_ats:
        specs_file = EVID / "e2e3_preview_specs.json"
        specs_file.write_text(json.dumps(same_scene_specs, indent=2))
        cmd = ["/mnt/c/ai_tools/agent/h3-join-qc", "--preview", str(dest_mp4), "--specs-json", str(specs_file)]
        for x in same_scene_ats:
            cmd += ["--at", f"{x:.4f}"]
        cmd += ["--project", PROJECT_ID, "--json"]
        jq_preview = json.loads(subprocess.check_output(cmd, text=True, env=QC_ENV, timeout=1800).strip().splitlines()[-1])

    d_after = discord_ext_count()
    summary = {
        "episode_id": ep_id,
        "preview_mp4": str(dest_mp4),
        "assembly_output_path": str(asm_path),
        "assembly_passed": report.get("passed"),
        "assembly_critical_failures": report.get("critical_failures"),
        "assembly_warnings": report.get("warnings"),
        "ffprobe_audit": ffp,
        "renders_used": db_renders_count(ep_id),
        "render_cap": RENDER_CAP,
        "discord_before": d_before,
        "discord_after": d_after,
        "discord_delta": d_after - d_before,
        "same_scene_join_timestamps": same_scene_ats,
        "preview_same_scene_join_qc": jq_preview,
        "cross_scene_transitions": cross_scene_transitions,
        "media_trims": [
            {
                "clip_index": m["clip_index"], "trim": m.get("trim"),
                "trim_snapped": m.get("trim_snapped"),
                "transition_from_prev": m.get("transition_from_prev"),
                "speech": m.get("speech"),
            }
            for m in media
        ],
        "clips": records,
    }
    SUMMARY_JSON.write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    print(
        f"[E2E-3 ASSEMBLED] {dest_mp4} | dur={ffp['v_dur_s']}s frames={ffp['frames']} "
        f"av_diff={ffp['av_diff_ms']}ms gt5ms={ffp['delta_gt_5ms_count']} "
        f"renders={summary['renders_used']}/{RENDER_CAP} discord_delta={summary['discord_delta']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
