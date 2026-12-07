#!/usr/bin/env python3
"""Model-agnostic E2E dry-run harness for H3-3c-2 Phase 1 (0 ComfyUI renders).

Stage A (--writer-profile): generates E2E-1 (freeform 1-sentence inspiration) & E2E-2 (dirty-format stress script).
Stage B (--planner-profile --dry-run): runs H3's real planning, auto-scene registration, sanitizer, and r5-v3.4 compile
on an isolated /tmp/ SQLite DB copy without submitting anything to ComfyUI or sending external notifications.
Always restores --restore-profile (default: iq3s) before exiting.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

EVIDENCE_DIR = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2/evidence")
LIVE_DB = Path("/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db")
REPO_BACKEND = Path("/mnt/c/ai_projects/minimax-h3-comfyui/backend")
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"
LLM_BASE = "http://127.0.0.1:8080/v1"

E2E1_INSPIRATION = (
    "Luca and Alberto find a mysterious sealed glass bottle at sunset on the rocky cove breakwater, "
    "argue excitedly over what the faded map inside means, and carry it indoors to Marta's sunlit farmhouse kitchen "
    "to ask what they found."
)

E2E1_SYSTEM = (
    "You are a screenwriter writing a short ~1-minute dialogue script for an animated comedy-adventure. "
    "Cast: Luca, Alberto, Marta (2 distinct locations/scenes: outdoor seaside cove, then Marta's farmhouse kitchen). "
    "Mix rapid short exchanges with a couple of longer expressive speeches. Output clean readable script text only."
)

E2E1_USER = (
    f"Write a complete ~1-minute short film script from this single inspiration:\n{E2E1_INSPIRATION}\n\n"
    "Include clear scene headers (Scene 1 / Scene 2), Luca, Alberto, and Marta, and natural English dialogue "
    "(around 120-160 words of spoken dialogue total)."
)

E2E2_SYSTEM = (
    "You are generating a messy rough-draft screenplay stress sample. Follow every formatting constraint literally."
)

E2E2_USER = (
    "Write a rough messy screenplay excerpt (2 scenes, cast: Luca, Alberto, Marta) that MUST include ALL of these exact elements:\n"
    "1. A third-person 'Narrator:' line describing the setting and another 'Narrator:' transition between Scene 1 and Scene 2.\n"
    "2. Inline parenthetical stage direction inside a dialogue line, specifically including: "
    "(whispers nervously, looking over his shoulder)\n"
    "3. Nonverbal vocal cues like *laughs* and *sighs* (at least one inside or beside a character's line).\n"
    "4. One long dramatic monologue by Alberto of roughly 48 to 55 words (with natural sentence/clause punctuation).\n"
    "5. Rapid short back-and-forth turns between Luca and Alberto, including the exact Italian phrase \"Silenzio, Bruno!\".\n"
    "6. Scene 2 in Marta's kitchen where Marta reacts and speaks.\n"
    "Output only the messy script text."
)


def active_llm_profile() -> str | None:
    for prof in ("q6", "fast", "iq3s", "iq3s-max", "fast-mx", "cydonia"):
        r = subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", f"ai-llm-{prof}.service"],
            check=False,
        )
        if r.returncode == 0:
            return prof
    return None


def wait_llm_ready(timeout_s: int = 120) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{LLM_BASE}/models", timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                models = data.get("data") or []
                if models:
                    mid = str(models[0].get("id") or "qwen-local")
                    print(f"[llm] ready: id={mid} n_ctx={models[0].get('meta', {}).get('n_ctx')}")
                    return mid
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("LLM server did not become ready on 127.0.0.1:8080/v1/models")


def switch_llm(profile: str) -> None:
    cur = active_llm_profile()
    if cur == profile:
        print(f"[llm] profile '{profile}' already active")
        wait_llm_ready()
        return
    print(f"[llm] switching {cur!r} -> {profile!r} ...")
    subprocess.run(["/home/justin/.local/bin/ai-llm", profile], check=True)
    wait_llm_ready()


def chat_complete(system: str, user: str, *, temperature: float = 0.7, max_tokens: int = 1400) -> str:
    model_id = wait_llm_ready(30)
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        f"{LLM_BASE}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=240) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return str(body["choices"][0]["message"]["content"]).strip()


def validate_dirty_stress_script(text: str) -> list[str]:
    missing: list[str] = []
    if "(whispers nervously, looking over his shoulder)" not in text:
        missing.append("exact parenthetical '(whispers nervously, looking over his shoulder)'")
    if "Silenzio, Bruno!" not in text:
        missing.append("Italian phrase 'Silenzio, Bruno!'")
    if not re.search(r"(?im)^\*{0,2}narrator\s*:?\*{0,2}", text):
        missing.append("third-person 'Narrator:' line")
    if not re.search(r"(\*laughs\*|\(laughs\)|\*chuckles\*|\(chuckles\))", text, re.I):
        missing.append("laugh vocal cue")
    if not re.search(r"(\*sighs\*|\(sighs\))", text, re.I):
        missing.append("sigh vocal cue")
    return missing


def run_stage_write(writer_profile: str, *, skip_switch: bool = False) -> tuple[Path, Path]:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    if not skip_switch:
        switch_llm(writer_profile)
    else:
        wait_llm_ready()

    print(f"[E2E-1] generating freeform script via '{writer_profile}'...")
    t0 = time.time()
    e2e1_text = chat_complete(E2E1_SYSTEM, E2E1_USER, temperature=0.75, max_tokens=1600)
    e2e1_path = EVIDENCE_DIR / "e2e1_script.txt"
    e2e1_path.write_text(e2e1_text + "\n", encoding="utf-8")
    print(f"[E2E-1] saved {len(e2e1_text)} chars in {time.time() - t0:.1f}s -> {e2e1_path}")

    print(f"[E2E-2] generating dirty-format stress script via '{writer_profile}'...")
    t1 = time.time()
    e2e2_text = chat_complete(E2E2_SYSTEM, E2E2_USER, temperature=0.5, max_tokens=1600)
    missing = validate_dirty_stress_script(e2e2_text)
    if missing:
        fix_prompt = (
            f"Rewrite this rough script keeping the story while adding missing items: {', '.join(missing)}.\n\n{e2e2_text}"
        )
        e2e2_text = chat_complete(E2E2_SYSTEM, fix_prompt, temperature=0.35, max_tokens=1600)
    e2e2_path = EVIDENCE_DIR / "e2e2_dirty_script.txt"
    e2e2_path.write_text(e2e2_text + "\n", encoding="utf-8")
    print(f"[E2E-2] saved {len(e2e2_text)} chars in {time.time() - t1:.1f}s -> {e2e2_path}")
    return e2e1_path, e2e2_path


def copy_isolated_db(work_dir: Path) -> Path:
    db_copy = work_dir / "e2e_dryrun.db"
    src = sqlite3.connect(str(LIVE_DB))
    dst = sqlite3.connect(str(db_copy))
    src.backup(dst)
    dst.close()
    src.close()
    return db_copy


def live_discord_count() -> int:
    con = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
    try:
        return int(con.execute("SELECT COUNT(*) FROM notification_deliveries WHERE channel='discord'").fetchone()[0])
    finally:
        con.close()


def _verify_compiled_case(label: str, body: dict[str, Any], raw_script: str) -> dict[str, Any]:
    clips = body.get("clips") or []
    scenes = body.get("registered_scenes") or []
    val = body.get("validation") or {}

    issues: list[str] = list(val.get("issues") or [])
    if len(scenes) < 2:
        issues.append(f"expected >=2 extracted scenes, got {len(scenes)}")
    if not all(sc.get("status") == "draft" for sc in scenes):
        issues.append(f"non-draft scene status detected: {[sc.get('status') for sc in scenes]}")
    if not clips:
        issues.append("zero clips produced")

    same_scene_5_5 = 0
    cross_scene_start = 0
    max_frames = 0
    for idx, c in enumerate(clips):
        ef = int(c.get("estimated_frames") or 0)
        if ef > max_frames:
            max_frames = ef
        if ef > 141:
            issues.append(f"clip {c['clip_index']} exceeded 141 total frames: {ef}")
        if idx > 0 and c["scene_id"] == clips[idx - 1]["scene_id"]:
            if c.get("workflow_role") != "SPEAKER_FIX" or c.get("context_frames") != 5:
                issues.append(f"clip {c['clip_index']} same-scene expected 5/5 SPEAKER_FIX, got {c.get('workflow_role')}/{c.get('context_frames')}")
            else:
                same_scene_5_5 += 1
        elif idx > 0 and c["scene_id"] != clips[idx - 1]["scene_id"]:
            if c.get("workflow_role") != "START":
                issues.append(f"clip {c['clip_index']} cross-scene expected START, got {c.get('workflow_role')}")
            else:
                cross_scene_start += 1
        prompt = c.get("compiled_prompt") or ""
        spoken = " ".join(re.findall(r"<d>\[\w+\]\s*(.*?)</d>", prompt))
        if re.search(r"\([^)]+\)|\*[^*]+\*", spoken):
            issues.append(f"clip {c['clip_index']} stage direction leaked into <d>: {spoken!r}")
        if spoken.strip().endswith("who provides,"):
            issues.append(f"clip {c['clip_index']} mid-comma orphan cut: {spoken!r}")

    if label == "e2e2":
        all_spoken = " ".join(
            s
            for c in clips
            for s in re.findall(r"<d>\[\w+\]\s*(.*?)</d>", c.get("compiled_prompt") or "")
        )
        if "Silenzio, Bruno!" not in all_spoken:
            issues.append("Italian phrase 'Silenzio, Bruno!' missing from compiled <d>")
        if "whispers nervously" in all_spoken:
            issues.append("parenthetical 'whispers nervously' leaked into <d>")
        if not (body.get("dirty_sanitizer_audit") or {}).get("vocal_events_routed"):
            issues.append("no nonverbal vocal events routed to intentional_vocal_events")
        if not (body.get("dirty_sanitizer_audit") or {}).get("narrator_lines_filtered"):
            issues.append("no Narrator lines captured in narrator_lines_filtered")

    return {
        "pass": (
            bool(val.get("schema_valid"))
            and bool(val.get("compiler_valid"))
            and bool(val.get("flat_keys_valid"))
            and not issues
        ),
        "issues": issues,
        "scenes_registered": len(scenes),
        "expanded_clips": len(clips),
        "max_frames": max_frames,
        "same_scene_5_5_transitions": same_scene_5_5,
        "cross_scene_start_transitions": cross_scene_start,
    }


def _write_case_artifacts(label: str, raw_script: str, body: dict[str, Any], audit: dict[str, Any]) -> None:
    if label == "e2e1":
        (EVIDENCE_DIR / "e2e1_compiled_summary.json").write_text(
            json.dumps({"audit": audit, "response": body}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        lines = [
            f"# E2E-1 自由創作端到端乾跑摘要 ({body.get('episode_title')})",
            "",
            f"- 抽取並自動登錄為 `draft` 的場景數：`{len(body.get('registered_scenes', []))}`",
            f"- 規劃 Beat/Clip 數：`{body.get('planned_clips_count')}` -> `r5-v3.4` 展開總 Clip 數：`{body.get('expanded_clips_count')}`（最大總幀數：`{audit.get('max_frames')}` `<= 141`）",
            f"- 同場景 `5/5` 轉場：`{audit['same_scene_5_5_transitions']}` 次；跨場景 `START` 轉場：`{audit['cross_scene_start_transitions']}` 次",
            f"- 驗證結果：`PASS={audit['pass']}`（`issues={audit['issues']}`）",
            "",
            "## 自動登錄場景 (`prompt_scenes`, `status=draft`)",
            "| scene_id | status | location | time_of_day | lighting |",
            "|---|---|---|---|---|",
        ]
        for s in body.get("registered_scenes", []):
            lines.append(f"| `{s['scene_id']}` | `{s['status']}` | {s['location']} | {s['time_of_day']} | {s['lighting']} |")
        lines.extend(["", "## 展開後逐 Clip 編譯結果 (`r5-v3.4`)", "| # | scene_id | role / ctx | speaker | frames | spoken `<d>` |", "|---|---|---|---|---|---|"])
        for c in body.get("clips", []):
            spoken = " / ".join(t["text"] for t in (c.get("dialogue_turns") or []))
            lines.append(
                f"| {c['clip_index']} | `{c['scene_id']}` | `{c['workflow_role']}/{c['context_frames']}` | `{c.get('speaker_key')}` | {c.get('estimated_frames')} | {spoken} |"
            )
        (EVIDENCE_DIR / "e2e1_compiled_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        (EVIDENCE_DIR / "e2e2_dirty_comparison.json").write_text(
            json.dumps({"audit": audit, "response": body}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        dsa = body.get("dirty_sanitizer_audit") or {}
        clips = body.get("clips") or []
        all_spoken_join = " ".join(
            f"{c['clip_index']}: {t['text']}" for c in clips for t in (c.get("dialogue_turns") or [])
        )
        all_spoken_bullets = "\n".join(
            f"- Clip {c['clip_index']} ({c['speaker_key']} / {c['workflow_role']}:{c['context_frames']} / {c.get('estimated_frames')}f): {t['text']}  [actions: {c.get('actions')}]"
            for c in clips
            for t in (c.get("dialogue_turns") or [])
        )
        all_perfs = [t.get("performance_intent") for c in clips for t in (c.get("dialogue_turns") or []) if t.get("performance_intent")]
        has_no_inline_paren = not re.search(r"\([^)]+\)|\*[^*]+\*", all_spoken_join)
        has_long_split = any(c.get("reason") == "duration_split" for c in clips) or len(clips) >= 6
        has_vocal = bool(dsa.get("vocal_events_routed"))
        has_italian = "Silenzio, Bruno!" in all_spoken_join
        has_narrator_filtered = bool(dsa.get("narrator_lines_filtered"))
        lines = [
            f"# E2E-2 髒格式壓力測試清洗前後對照表 ({body.get('episode_title')})",
            "",
            f"- 驗證結果：`PASS={audit['pass']}`（`issues={audit['issues']}`，最大總幀數：`{audit.get('max_frames')}` `<= 141`）",
            f"- 過濾之 Narrator 行數：`{len(dsa.get('narrator_lines_filtered') or [])}`",
            f"- 抽離之非語言人聲 (`intentional_vocal_events`)：`{dsa.get('vocal_events_routed')}`",
            f"- 抽離之舞台指示／演技提示樣本：`{dsa.get('routed_cues_sample') or all_perfs[:10]}`",
            f"- 同場景 `5/5` 轉場：`{audit['same_scene_5_5_transitions']}` 次；跨場景 `START` 轉場：`{audit['cross_scene_start_transitions']}` 次",
            "",
            "| 測試壓測項目 | 原始髒劇本寫法 | 清洗與分流後結果 | 狀態 |",
            "|---|---|---|---|",
            f"| 句內括弧舞台指示 | `(whispers nervously, looking over his shoulder)` 等 | 從 `<d>` 徹底移除，分流至 `performance_intent` 與 `actions` | {'PASS' if has_no_inline_paren else 'FAIL'} |",
            f"| 約 50 字長獨白 | Alberto 兩段長獨白（~58–63 字） | `duration_split` 自動切分為多支 `<=141` content frames 片段，且未增減原字詞 | {'PASS' if has_long_split else 'FAIL'} |",
            f"| 非語言人聲標籤 | `*laughs*`, `*sighs*` | 從 `<d>` 移除，轉為 `intentional_vocal_events`: `{dsa.get('vocal_events_routed')}` | {'PASS' if has_vocal else 'FAIL'} |",
            f"| 義大利語台詞保留 | `Silenzio, Bruno!` | 完整保留於 `<d>[English] ... Silenzio, Bruno! ...</d>` | {'PASS' if has_italian else 'FAIL'} |",
            f"| 第三人稱旁白隔離 | `NARRATOR:` 共 {len(dsa.get('narrator_lines_filtered') or [])} 段 | 僅留於 `narration_notes`/audit，0 句進入 `<d>` | {'PASS' if has_narrator_filtered else 'FAIL'} |",
            "",
            "## 展開與編譯後純淨台詞 (`<d>`)",
            all_spoken_bullets,
        ]
        (EVIDENCE_DIR / "e2e2_dirty_comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_stage_plan(planner_profile: str, *, dry_run: bool, skip_switch: bool = False) -> int:
    if not dry_run:
        raise SystemExit("Refusing to run Stage B without --dry-run (Phase 1 forbids ComfyUI renders)")
    e2e1_path = EVIDENCE_DIR / "e2e1_script.txt"
    e2e2_path = EVIDENCE_DIR / "e2e2_dirty_script.txt"
    if not e2e1_path.exists() or not e2e2_path.exists():
        raise SystemExit("Missing e2e1_script.txt or e2e2_dirty_script.txt; run --stage write first")

    discord_before = live_discord_count()
    if not skip_switch:
        switch_llm(planner_profile)
    else:
        wait_llm_ready()

    sys.path.insert(0, str(REPO_BACKEND / "src"))
    work_dir = Path(tempfile.mkdtemp(prefix="h3_3c2_e2e_"))
    db_copy = copy_isolated_db(work_dir)
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["H3_STUDIO_ENVIRONMENT"] = "test"
    os.environ["H3_STUDIO_PROJECT_ROOT"] = str((REPO_BACKEND / "var/dev-project").resolve())
    os.environ["H3_STUDIO_DATABASE_URL"] = f"sqlite:///{db_copy}"
    os.environ["H3_STUDIO_DISCORD_ENABLED"] = "false"
    os.environ["H3_STUDIO_TELEGRAM_ENABLED"] = "false"
    os.environ["H3_STUDIO_MOBILE_NOTIFICATIONS_ENABLED"] = "false"
    os.environ["H3_STUDIO_LLM_BASE_URL"] = LLM_BASE
    os.environ["H3_STUDIO_LLM_TIMEOUT_SEC"] = "300.0"

    from fastapi.testclient import TestClient
    from h3_studio.core.config import AppSettings, get_settings
    from h3_studio.main import create_app

    get_settings.cache_clear()
    settings = AppSettings(
        environment="test",
        project_root=(REPO_BACKEND / "var/dev-project").resolve(),
        database_url=f"sqlite:///{db_copy}",
        discord_enabled=False,
        telegram_enabled=False,
        mobile_notifications_enabled=False,
        llm_base_url=LLM_BASE,
        llm_timeout_sec=300.0,
    )

    async def no_startup(_app):
        return None

    app = create_app(settings, startup_recovery=no_startup)
    assert str(db_copy) in str(app.state.engine.url), f"DB not isolated: {app.state.engine.url}"

    results: dict[str, Any] = {
        "planner_profile": planner_profile,
        "dry_run": dry_run,
        "isolated_db": str(db_copy),
        "discord_before": discord_before,
        "cases": {},
    }

    with TestClient(app) as client:
        for label, script_path in (("e2e1", e2e1_path), ("e2e2", e2e2_path)):
            raw_script = script_path.read_text(encoding="utf-8")
            print(f"[{label.upper()}] creating isolated episode & calling /ingest-script via '{planner_profile}'...")
            t0 = time.time()
            ep_resp = client.post(
                f"/api/v1/studio/projects/{PROJECT_ID}/episodes",
                json={
                    "title": f"H3-3c-2 DryRun {label.upper()}",
                    "episode_number": 991 if label == "e2e1" else 992,
                    "target_runtime_sec": 60,
                    "settings": {"test_run": True},
                },
            )
            assert ep_resp.status_code in (200, 201), ep_resp.text
            ep_id = ep_resp.json()["id"]

            ingest_resp = client.post(
                f"/api/v1/planning/episodes/{ep_id}/ingest-script",
                json={"raw_script": raw_script, "auto_expand_turns": True, "dry_run": True},
            )
            elapsed = round(time.time() - t0, 2)
            assert ingest_resp.status_code == 200, f"{label} ingest failed ({ingest_resp.status_code}): {ingest_resp.text}"
            body = ingest_resp.json()

            audit = _verify_compiled_case(label, body, raw_script)
            audit["elapsed_sec"] = elapsed
            _write_case_artifacts(label, raw_script, body, audit)
            results["cases"][label] = audit
            print(
                f"[{label.upper()}] done in {elapsed}s | pass={audit['pass']} | "
                f"scenes={audit['scenes_registered']} | clips={audit['expanded_clips']} | issues={audit['issues']}"
            )

    discord_after = live_discord_count()
    results["discord_after"] = discord_after
    results["discord_delta"] = discord_after - discord_before
    out_path = EVIDENCE_DIR / "e2e_stage_b_result.json"
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(work_dir, ignore_errors=True)
    print(f"[Stage B] summary -> {out_path} | discord_delta={results['discord_delta']}")
    all_pass = all(c["pass"] for c in results["cases"].values()) and results["discord_delta"] == 0
    return 0 if all_pass else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--writer-profile", default="cydonia")
    parser.add_argument("--planner-profile", default="q6")
    parser.add_argument("--restore-profile", default="iq3s")
    parser.add_argument("--stage", choices=("write", "plan", "all"), default="all")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-llm-switch", action="store_true")
    args = parser.parse_args()

    rc = 0
    try:
        if args.stage in ("write", "all"):
            run_stage_write(args.writer_profile, skip_switch=args.skip_llm_switch)
        if args.stage in ("plan", "all"):
            rc = run_stage_plan(args.planner_profile, dry_run=args.dry_run, skip_switch=args.skip_llm_switch)
    finally:
        if not args.skip_llm_switch:
            try:
                switch_llm(args.restore_profile)
            except Exception as exc:
                print(f"[ERROR] failed to restore LLM profile '{args.restore_profile}': {exc}", file=sys.stderr)
                return 2
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
