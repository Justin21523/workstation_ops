#!/usr/bin/python3
"""H3-3c-2 Stage 2B Step 4: Build storyboard sheet, archive test episode, disarm h3_test_flag, verify invariants, and emit result.json."""

from __future__ import annotations

import collections
import json
import sqlite3
import statistics
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag

API = "http://127.0.0.1:8000/api/v1"
DB_PATH = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2_final")
EVID = BASE_DIR / "evidence"
PREVIEWS = BASE_DIR / "previews"


def api_post(path: str) -> Any:
    req = urllib.request.Request(API + path, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
    with OPENER.open(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def discord_ext_count() -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return int(db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0])
    finally:
        db.close()


def build_storyboard_sheet(summary: dict[str, Any], out_png: Path) -> None:
    video = Path(summary["preview_mp4"])
    trims = summary["media_trims"]
    t = 0.0
    mids: dict[int, float] = {}
    for m in trims:
        tr = m.get("transition_from_prev")
        if tr == "fade_black" and m["clip_index"] > 1:
            t += 4 / 24.0
        elif tr == "dissolve" and m["clip_index"] > 1:
            t -= 8 / 24.0
        sn = m.get("trim_snapped") or {}
        nf = (sn["end_frame"] - sn["start_frame"]) if sn.get("end_frame") is not None else round((m["trim"]["end_sec"] - m["trim"]["start_sec"]) * 24)
        mids[m["clip_index"]] = round(t + (nf / 24.0) * 0.5, 3)
        t += nf / 24.0

    picks = [
        (1, "Dawn Empty"), (2, "Harbor START"), (4, "2-Cast Banter"), (10, "*laughs*"),
        (22, "Silenzio, Bruno!"), (30, "Close-Up"), (32, "Act I Exit"), (33, "Cliff Empty"),
        (34, "Cliff START"), (45, "Marta Joins 3-Cast"), (52, "Cliff Exchange"), (60, "3-Cast OTS"),
        (66, "Act II Exit"), (67, "Kitchen Night"), (75, "*sighs* Monologue"), (77, "40-Yr Pier"),
        (80, "Monologue End"), (86, "First Light"), (92, "Reconciliation"), (95, "Finale Tilt-Up"),
    ]
    cols, rows = 4, 5
    tw, th = 368, 208
    pad = 10
    header_h = 26
    canvas = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + header_h + pad) + pad), (18, 22, 30))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    tmp_dir = EVID / "_tmp_frames"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for i, (cidx, tag) in enumerate(picks):
        c = summary["clips"][cidx - 1]
        ts = mids[cidx]
        frame_jpg = tmp_dir / f"f_{cidx:02d}.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{ts:.3f}", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(frame_jpg)],
            capture_output=True, check=True,
        )
        im = Image.open(frame_jpg).resize((tw, th), Image.Resampling.LANCZOS)
        r_i, c_i = divmod(i, cols)
        x = pad + c_i * (tw + pad)
        y = pad + r_i * (th + header_h + pad)
        draw.rectangle([x, y, x + tw, y + header_h - 2], fill=(32, 39, 52))
        label = f"#{cidx} ({ts:.1f}s) {tag} | {c['shot_size']}+{c['camera_movement']} [{len(c['present'])}p]"
        draw.text((x + 6, y + 7), label[:54], fill=(235, 240, 248), font=font)
        canvas.paste(im, (x, y + header_h))

    canvas.save(out_png)
    for f in tmp_dir.glob("*.jpg"):
        f.unlink()
    tmp_dir.rmdir()
    print(f"[STORYBOARD] saved {out_png} ({canvas.size[0]}x{canvas.size[1]})", flush=True)


def main() -> int:
    summary = json.loads((EVID / "e2e3_summary.json").read_text(encoding="utf-8"))
    ep_id = summary["episode_id"]

    storyboard = EVID / "e2e3_storyboard_sheet.png"
    build_storyboard_sheet(summary, storyboard)

    # Archive test episode & clear h3_test_flag
    arch = api_post(f"/studio/episodes/{ep_id}/archive")
    h3_test_flag.disarm()

    d_now = discord_ext_count()
    d_before = summary["discord_before"]
    d_delta = d_now - d_before

    # System verification
    dmesg = subprocess.run(["dmesg", "-T"], capture_output=True, text=True, check=False)
    oom_count = sum(1 for ln in dmesg.stdout.splitlines() if "Out of memory" in ln)
    gw = subprocess.check_output(["systemctl", "--user", "is-active", "hermes-gateway"], text=True).strip()
    iq3s = subprocess.check_output(["systemctl", "--user", "is-active", "ai-llm-iq3s"], text=True).strip()
    global_pc = subprocess.check_output(
        ["/mnt/c/ai_projects/minimax-h3-comfyui/backend/.venv/bin/python", "-c", "from h3_studio.core.config import get_settings; print(get_settings().prompt_compiler)"],
        text=True,
    ).strip()

    clips = summary["clips"]
    spoken = [c for c in clips if not c["is_empty"]]
    empty = [c for c in clips if c["is_empty"]]
    cers = [float(c["final_qc"]["cer"]) for c in spoken if c["final_qc"] and c["final_qc"].get("cer") is not None]
    joins_preview = (summary.get("preview_same_scene_join_qc") or {}).get("joins") or []
    preview_join_verdicts = dict(collections.Counter(j.get("verdict") for j in joins_preview))
    single_join_verdicts = dict(collections.Counter(c["join_qc_single"]["join_verdict"] for c in clips if c.get("join_qc_single")))

    # Per-speaker voice QC breakdown
    speaker_voice = collections.defaultdict(lambda: collections.Counter())
    for c in spoken:
        for t in (c["final_qc"] or {}).get("turns") or []:
            speaker_voice[t["speaker"]][t["verdict"]] += 1

    # Inspect camera & transitions
    result = {
        "stage": "H3-3c-2_stage2b_e2e3_6min_acceptance",
        "date": "2026-12-06",
        "episode_id": ep_id,
        "episode_archived": True,
        "archive_response_status": arch.get("status"),
        "ws_patches_commits_stage2b": ["1f11298", "33630c5", "d75088a"],
        "ws_patches_head": subprocess.check_output(["git", "-C", "/mnt/c/ai_projects/minimax-h3-comfyui", "rev-parse", "--short", "HEAD"], text=True).strip(),
        "global_prompt_compiler": global_pc,
        "ai_llm_profile_active": iq3s,
        "hermes_gateway": gw,
        "h3_test_flag_active": False,
        "discord_before": d_before,
        "discord_after": d_now,
        "discord_delta": d_delta,
        "oom_count": oom_count,
        "renders_used": summary["renders_used"],
        "render_cap": summary["render_cap"],
        "total_clips": len(clips),
        "empty_clips": len(empty),
        "spoken_clips": len(spoken),
        "total_rerolls": sum(c["rerolls"] for c in clips),
        "ffprobe_audit": summary["ffprobe_audit"],
        "assembly_passed": summary["assembly_passed"],
        "assembly_critical_failures": summary["assembly_critical_failures"],
        "cer_mean": round(statistics.mean(cers), 4),
        "cer_max": max(cers),
        "cer_lte_010": f"{sum(x <= 0.10 for x in cers)}/{len(cers)}",
        "words_complete": f"{sum(1 for c in spoken if (c['final_qc'] or {}).get('words_complete'))}/{len(spoken)}",
        "text_verdicts": dict(collections.Counter((c["final_qc"] or {}).get("text") for c in spoken)),
        "voice_verdicts": dict(collections.Counter((c["final_qc"] or {}).get("voice") for c in spoken)),
        "voice_by_speaker": {k: dict(v) for k, v in speaker_voice.items()},
        "mouth_verdicts": dict(collections.Counter((c["final_qc"] or {}).get("mouth") for c in spoken)),
        "empty_people_verdicts": [
            {"clip_index": c["clip_index"], "verdict": (c["final_qc"] or {}).get("people"), "largest_person_height": (c["final_qc"] or {}).get("largest_person_height")}
            for c in empty
        ],
        "join_qc_single": single_join_verdicts,
        "join_qc_preview": {
            "total": len(joins_preview),
            "verdicts": preview_join_verdicts,
        },
        "camera_grammar": {
            "shot_sizes": dict(collections.Counter(c["shot_size"] for c in clips)),
            "camera_angles": dict(collections.Counter(c["camera_angle"] for c in clips)),
            "camera_movements": dict(collections.Counter(c["camera_movement"] for c in clips)),
            "cross_scene_transitions": summary["cross_scene_transitions"],
        },
        "noncommercial_components": [
            {
                "component": "Qwen-Image-2.1 (via img-gen --engine qwen-turbo)",
                "usage": "Empty establishing plate image generation for harbor_stone_pier_dawn and lighthouse_cliffside_steps_afternoon",
                "license": "Qwen-Image-2.1 non-commercial component (research/acceptance test only)",
            }
        ],
        "artifacts": {
            "preview_mp4": str(summary["preview_mp4"]),
            "storyboard_png": str(storyboard),
            "script_txt": str(EVID / "e2e3_script.txt"),
            "empty_plates_json": str(EVID / "empty_plates.json"),
        },
    }
    (BASE_DIR / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print("[FINALIZE DONE]", json.dumps({
        "dur_s": result["ffprobe_audit"]["v_dur_s"],
        "av_diff_ms": result["ffprobe_audit"]["av_diff_ms"],
        "gt5ms": result["ffprobe_audit"]["delta_gt_5ms_count"],
        "renders": f"{result['renders_used']}/{result['render_cap']}",
        "discord_delta": result["discord_delta"],
        "global_pc": result["global_prompt_compiler"],
        "voice_by_speaker": result["voice_by_speaker"],
        "join_qc_preview": result["join_qc_preview"],
    }, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
