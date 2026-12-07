#!/usr/bin/python3
"""H3-3c-2 Stage 2B Step 1: Generate >=6min 3-act E2E-3 script via cydonia, plan via q6 (dry-run then live ingest), restore iq3s."""

from __future__ import annotations

import collections
import json
import re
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
LLM_URL = "http://127.0.0.1:8080/v1/chat/completions"
DB_PATH = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db"
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"
AI_LLM = "/home/justin/.local/bin/ai-llm"

BASE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2_final")
EVID = BASE_DIR / "evidence"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

ACT_SPECS = [
    (
        "ACT I",
        "ACT I — SCENE 1: EXT. HARBOR STONE PIER - DAWN (rose-gold mist over calm water).\n"
        "Start with `[EMPTY ESTABLISHING SHOT]` (1 sentence describing the uninhabited misty dawn harbor pier before anyone arrives).\n"
        "Then write 18 to 21 speaking turns between LUCA and ALBERTO totaling 290 to 340 spoken words (average 15-18 words per line, rich natural dialogue, including lively banter, 2-3 brisk exchanges, Alberto `*laughs*`, and Luca saying `\"Silenzio, Bruno!\"`).",
        260, 380, 15, 25,
    ),
    (
        "ACT II",
        "ACT II — SCENE 2: EXT. LIGHTHOUSE CLIFFSIDE STEPS - AFTERNOON (bright golden afternoon sun on coastal steps).\n"
        "Start with `[EMPTY ESTABLISHING SHOT]` (1 sentence describing the uninhabited sun-drenched coastal stone steps and lighthouse before anyone arrives).\n"
        "Then write 18 to 21 speaking turns totaling 300 to 360 spoken words: LUCA and ALBERTO climb urgently (`(catching his breath)` / `(leaning against the stone rail)`), then MARTA joins for dynamic 3-way conversation (average 15-18 words per line).",
        270, 390, 15, 26,
    ),
    (
        "ACT III",
        "ACT III — SCENE 3: INT. MARTA'S FARMHOUSE KITCHEN - NIGHT (warm amber pendant lamp lighting inside wooden kitchen).\n"
        "Write 17 to 21 speaking turns totaling 320 to 380 spoken words: LUCA, ALBERTO, and MARTA gather around the kitchen table. Include ONE heartfelt ~65-word monologue by ALBERTO (4-5 full punctuated sentences about family, dignity, and standing tall, with `*sighs*`), followed by warm 3-way reconciliation.",
        290, 410, 14, 25,
    ),
]


def draft_act_with_cydonia(act_name: str, spec: str, prior_summary: str, min_w: int, max_w: int, min_t: int, max_t: int) -> str:
    base_prompt = (
        f"Write {act_name} of the 3-act screenplay 'The Stone Pier' featuring ONLY Luca, Alberto, and Marta.\n"
        f"{prior_summary}\nRequirements:\n{spec}\n"
        "Format every dialogue line strictly as `LUCA: text`, `ALBERTO: text`, or `MARTA: text` (NO bold markdown, NO multi-line speeches split across blank lines). Output ONLY this Act."
    )
    txt = call_llm(base_prompt, max_tokens=2048, temp=0.68)
    wc, tc = count_dialogue_words(txt)
    print(f"[CYDONIA {act_name}] attempt 1 words={wc}, turns={tc}", flush=True)
    for att in range(2, 4):
        if min_w <= wc <= max_w and min_t <= tc <= max_t:
            break
        hint = (
            f"Make lines slightly fuller (15-20 words each) so spoken words reach {(min_w + max_w)//2} words across {(min_t + max_t)//2} turns."
            if wc < min_w
            else f"Trim excess short lines cleanly so total is strictly {min_w}-{max_w} words and {min_t}-{max_t} turns."
        )
        txt = call_llm(
            f"Revise {act_name} cleanly (currently {wc} words, {tc} turns; target {min_w}-{max_w} words, {min_t}-{max_t} turns). {hint} Keep `SPEAKER: line` format and all required cues/empty shot marker. Output ONLY {act_name}:\n\n{txt}",
            max_tokens=2048,
            temp=0.55,
        )
        wc, tc = count_dialogue_words(txt)
        print(f"[CYDONIA {act_name}] attempt {att} words={wc}, turns={tc}", flush=True)
    return txt


def api(method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 420) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} {method} {path}: {exc.read().decode('utf-8', errors='replace')}") from exc


def call_llm(prompt: str, *, max_tokens: int = 6144, temp: float = 0.7) -> str:
    payload = {
        "model": "qwen-local",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temp,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(LLM_URL, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    with OPENER.open(req, timeout=600) as resp:
        d = json.load(resp)
    return d["choices"][0]["message"]["content"].strip()


def discord_ext_count() -> int:
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return int(db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0])
    finally:
        db.close()


def switch_llm(profile: str) -> None:
    print(f"[LLM] switching -> {profile} ...", flush=True)
    subprocess.run([AI_LLM, profile], check=True, timeout=600)
    subprocess.run([AI_LLM, "status"], check=True, timeout=60)


def count_dialogue_words(script: str) -> tuple[int, int]:
    """Return (spoken_words, spoken_turns) parsing both `SPEAKER: line` and two-line screenplay format."""
    words = 0
    turns = 0
    cur_spk = None
    for ln in script.splitlines():
        s = re.sub(r"[*_`]+", "", ln).strip()
        m_colon = re.match(r"^(LUCA|ALBERTO|MARTA)(?:\s*\([^)]*\))?\s*:\s*(.+)$", s, re.I)
        if m_colon:
            cur_spk = None
            turns += 1
            cleaned = re.sub(r"\([^)]*\)", "", m_colon.group(2))
            words += len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", cleaned))
        elif re.fullmatch(r"(LUCA|ALBERTO|MARTA)(?:\s*\([^)]*\))?", s, re.I):
            cur_spk = s
            turns += 1
        elif not s or ln.strip().startswith(("#", "---", "*[", "[")):
            cur_spk = None
        elif cur_spk:
            cleaned = re.sub(r"\([^)]*\)", "", s)
            words += len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", cleaned))
    return words, turns


def analyze_ingest(res: dict[str, Any]) -> dict[str, Any]:
    clips = res.get("clips") or []
    sizes = collections.Counter(c.get("shot_size") or "unset" for c in clips)
    angles = collections.Counter(c.get("camera_angle") or "unset" for c in clips)
    moves = collections.Counter(c.get("camera_movement") or "unset" for c in clips)
    max_f = max((int(c.get("estimated_frames") or 0) for c in clips), default=0)
    # Estimate net playable runtime (~new frames / 24 + cross-scene pause + realistic speech padding)
    net_sec = 0.0
    for c in clips:
        f = int(c.get("estimated_frames") or 107)
        ctx = int(c.get("context_frames") or 0)
        net_sec += max(1, f - ctx) / 24.0
        if c.get("transition_mode") == "NEW_SCENE_REESTABLISH" and c["clip_index"] > 1:
            net_sec += 0.25
    empty_clips = [c["clip_index"] for c in clips if not (c.get("dialogue_turns") or []) and not (c.get("intentional_vocal_events") or [])]
    cross_scenes = [
        {"clip_index": c["clip_index"], "scene_id": c["scene_id"], "transition_style": c.get("transition_style")}
        for c in clips
        if c.get("transition_mode") == "NEW_SCENE_REESTABLISH"
    ]
    return {
        "expanded_clips_count": len(clips),
        "planned_clips_count": res.get("planned_clips_count"),
        "max_frames": max_f,
        "estimated_runtime_sec": round(net_sec, 2),
        "shot_size_count": len(sizes),
        "shot_sizes": dict(sizes),
        "camera_angle_count": len(angles),
        "camera_angles": dict(angles),
        "camera_movement_count": len(moves),
        "camera_movements": dict(moves),
        "empty_clip_indices": empty_clips,
        "cross_scene_entries": cross_scenes,
        "validation_issues": (res.get("validation") or {}).get("issues") or [],
    }


def main() -> int:
    EVID.mkdir(parents=True, exist_ok=True)
    d_before = discord_ext_count()
    script_path = EVID / "e2e3_script.txt"
    dry_eid = None
    live_eid = None

    try:
        # Step 1.1: Generate rich ~900-1,060 spoken-word / 50-72 turn 3-act screenplay via Cydonia (Act by Act)
        existing_wc, existing_turns = count_dialogue_words(script_path.read_text(encoding="utf-8")) if script_path.is_file() else (0, 0)
        if 860 <= existing_wc <= 1120 and 40 <= existing_turns <= 76:
            script_text = script_path.read_text(encoding="utf-8")
            print(f"[CYDONIA] Reusing existing script (words={existing_wc}, turns={existing_turns})", flush=True)
        else:
            switch_llm("cydonia")
            parts = []
            prior = ""
            for act_name, spec, min_w, max_w, min_t, max_t in ACT_SPECS:
                act_txt = draft_act_with_cydonia(act_name, spec, prior, min_w, max_w, min_t, max_t)
                parts.append(act_txt)
                prior += f"\nPreviously in {act_name}: Luca, Alberto, and Marta continue the coastal harbor & lighthouse mystery seamlessly."
            script_text = "# THE STONE PIER\n\n" + "\n\n---\n\n".join(parts) + "\n"
            wc, tc = count_dialogue_words(script_text)
            print(f"[CYDONIA] Combined 3-Act script spoken words={wc}, turns={tc}", flush=True)
            assert 820 <= wc <= 1180, f"Script word count out of safe range: {wc} (turns={tc})"
            assert "silenzio, bruno" in script_text.lower(), "Missing required phrase 'Silenzio, Bruno!'"
            assert script_text.lower().count("[empty establishing shot]") >= 2, "Missing 2+ [EMPTY ESTABLISHING SHOT] markers"
            assert re.search(r"\*(?:laughs|sighs|chuckles|gasps)\*", script_text, re.I), "Missing *vocal cue* (*laughs*/*sighs*)"
            script_path.write_text(script_text, encoding="utf-8")

        # Step 1.2: Plan & verify dry-run -> live ingest via q6
        switch_llm("q6")
        creative_dir = (
            "CRITICAL JSON TOKEN BUDGET RULE: Emit 20 to 24 ExtractedScriptClip objects total (pack 2-3 consecutive dialogue lines into each clip; keep every purpose/story_intent/camera/actions/continuity/ending_state string concise <= 10 words so total JSON stays ~5000 tokens and responds fast). "
            "Preserve BOTH '[EMPTY ESTABLISHING SHOT]' moments as standalone clips with present_subject_keys=[], dialogue_turns=[], and empty_scene camera/actions. "
            "Set each scene's time_of_day and distinct lighting cleanly (dawn rose-gold mist vs bright afternoon cliff sunlight vs warm amber night kitchen lamp). "
            "Use >= 5 distinct shot_size values, >= 6 distinct camera_movement values, and transition_style='fade_black' or 'dissolve' at scene boundaries."
        )

        # Dry-run episode (temporary, archived immediately)
        ep_dry = api("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
            "title": "H3-3c-2 Stage2B E2E3 Dryrun",
            "target_runtime_sec": 380,
            "bible": {"title": "H3-3c-2 Stage2B E2E3 Dryrun", "target_runtime_sec": 380},
            "settings": {"automation_mode": "MANUAL", "test_run": True},
        })
        dry_eid = ep_dry["id"]
        h3_test_flag.arm(180, episode_ids=[dry_eid], note="h3_3c2_2b_dryrun")

        dry_res = api("POST", f"/planning/episodes/{dry_eid}/ingest-script", {
            "raw_script": script_text,
            "creative_direction": creative_dir,
            "auto_expand_turns": True,
            "dry_run": True,
        }, timeout=600)
        dry_stats = analyze_ingest(dry_res)
        EVID.joinpath("e2e3_q6_dryrun.json").write_text(json.dumps({"stats": dry_stats, "ingest": dry_res}, indent=2, ensure_ascii=False))
        print("[Q6 DRYRUN STATS]", json.dumps(dry_stats, ensure_ascii=False), flush=True)

        assert not dry_stats["validation_issues"], f"Dryrun issues: {dry_stats['validation_issues']}"
        assert dry_stats["max_frames"] <= 141, f"Max frames exceeded: {dry_stats['max_frames']}"
        assert dry_stats["estimated_runtime_sec"] >= 370.0, f"Estimated runtime too short: {dry_stats['estimated_runtime_sec']}s < 370s"
        assert dry_stats["shot_size_count"] >= 5 and dry_stats["camera_movement_count"] >= 6, f"Low variety: {dry_stats}"
        assert len(dry_stats["empty_clip_indices"]) >= 2, f"Expected >=2 empty shots, got: {dry_stats['empty_clip_indices']}"

        api("POST", f"/studio/episodes/{dry_eid}/archive", {})
        dry_eid = None

        # Live E2E-3 test episode
        ep_live = api("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
            "title": "H3-3c-2 Stage2B E2E3 Full 6min",
            "target_runtime_sec": 390,
            "bible": {"title": "H3-3c-2 Stage2B E2E3 Full 6min", "target_runtime_sec": 390},
            "settings": {"automation_mode": "MANUAL", "test_run": True},
        })
        live_eid = ep_live["id"]
        h3_test_flag.arm(360, episode_ids=[live_eid], note="h3_3c2_2b_live_e2e3")

        live_res = api("POST", f"/planning/episodes/{live_eid}/ingest-script", {
            "raw_script": script_text,
            "creative_direction": creative_dir,
            "auto_expand_turns": True,
            "dry_run": False,
        }, timeout=600)
        first_scene = (
            live_res["registered_scenes"][0]["scene_id"]
            if live_res.get("registered_scenes")
            else live_res["clips"][0]["scene_id"]
        )
        api("PUT", f"/episodes/{live_eid}/prompt-compiler", {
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
        live_stats = analyze_ingest(live_res)
        EVID.joinpath("e2e3_live_ingest.json").write_text(json.dumps({"stats": live_stats, "ingest": live_res}, indent=2, ensure_ascii=False))
        print("[Q6 LIVE INGEST]", json.dumps(live_stats, ensure_ascii=False), flush=True)

    finally:
        if dry_eid:
            try:
                api("POST", f"/studio/episodes/{dry_eid}/archive", {})
            except Exception:
                pass
        switch_llm("iq3s")

    # Step 1.3: Verify 127.0.0.1:8080 and hermes-gateway active + Beat budgets in DB
    gw = subprocess.check_output(["systemctl", "--user", "is-active", "hermes-gateway"], text=True).strip()
    d_after = discord_ext_count()
    wc_final, tc_final = count_dialogue_words(script_path.read_text(encoding="utf-8"))
    meta = {
        "live_episode_id": live_eid,
        "hermes_gateway": gw,
        "discord_delta": d_after - d_before,
        "spoken_words": wc_final,
        "spoken_turns": tc_final,
    }
    EVID.joinpath("e2e3_episode.json").write_text(json.dumps(meta, indent=2))
    print("[STEP 1 DONE]", json.dumps(meta), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
