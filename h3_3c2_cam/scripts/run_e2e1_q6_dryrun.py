#!/usr/bin/python3
"""Step 2.5: Run isolated 0-render q6 cinematic ingestion dry-run on E2E-1 script, then restore iq3s."""

from __future__ import annotations

import collections
import json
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
PROJECT_ID = "06e7950c-0690-4853-9da3-74474b101ff0"
AI_LLM = "/home/justin/.local/bin/ai-llm"
E2E1_SCRIPT = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2/evidence/e2e1_script.txt")
EVID = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2_cam/evidence")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 360) -> Any:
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


def switch_llm(profile: str) -> None:
    print(f"[LLM] switching -> {profile} ...", flush=True)
    subprocess.run([AI_LLM, profile], check=True, timeout=600)
    subprocess.run([AI_LLM, "status"], check=True, timeout=60)


def main() -> int:
    d_before = discord_ext_count()
    ep = api("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
        "title": "H3-3c-2 Cam E2E1 Cinematic Dryrun",
        "target_runtime_sec": 60,
        "bible": {"title": "H3-3c-2 Cam E2E1 Cinematic Dryrun", "target_runtime_sec": 60},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    eid = ep["id"]
    h3_test_flag.arm(60, episode_ids=[eid], note="h3_3c2_cam_q6_dryrun")
    res = None
    try:
        switch_llm("q6")
        t0 = time.time()
        res = api("POST", f"/planning/episodes/{eid}/ingest-script", {
            "raw_script": E2E1_SCRIPT.read_text(encoding="utf-8"),
            "auto_expand_turns": True,
            "dry_run": True,
        })
        res["_elapsed_sec"] = round(time.time() - t0, 2)
    finally:
        switch_llm("iq3s")
        try:
            api("POST", f"/studio/episodes/{eid}/archive", {})
        except Exception as exc:
            print(f"[WARN] archive dryrun ep failed: {exc}", flush=True)
        h3_test_flag.disarm()

    EVID.joinpath("e2e1_q6_dryrun.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    clips = res.get("clips") or []
    sizes = collections.Counter(c.get("shot_size") or "unset" for c in clips)
    angles = collections.Counter(c.get("camera_angle") or "unset" for c in clips)
    moves = collections.Counter(c.get("camera_movement") or "unset" for c in clips)
    transitions = [
        {
            "clip_index": c["clip_index"],
            "scene_id": c["scene_id"],
            "transition_mode": c["transition_mode"],
            "transition_style": c.get("transition_style"),
        }
        for c in clips
        if c.get("transition_mode") == "NEW_SCENE_REESTABLISH"
    ]
    d_after = discord_ext_count()

    md = [
        "# E2E-1 電影鏡頭規劃 `q6` 0 渲染乾跑報告",
        "",
        f"- **Episode ID**: `{eid}`（已封存、`dry_run=True`、`0` 次渲染）",
        f"- **耗時**：`{res.get('_elapsed_sec')}s`｜展開片段數：**`{len(clips)}`**｜驗證問題：`{res.get('validation', {}).get('issues')}`",
        f"- **Discord 外洩增量**：`{d_after - d_before}`",
        "",
        "## 鏡頭多樣性統計",
        f"- **景別 (`shot_size`, {len(sizes)} 種)**：`{dict(sizes)}`",
        f"- **角度 (`camera_angle`, {len(angles)} 種)**：`{dict(angles)}`",
        f"- **運鏡 (`camera_movement`, {len(moves)} 種)**：`{dict(moves)}`",
        f"- **跨場轉場設定**：`{transitions}`",
        "",
        "## 逐鏡明細",
        "| Clip | Scene | Role | Size | Angle | Movement | Transition | Camera Prose |",
        "|---:|---|---|---|---|---|---|---|",
    ]
    for c in clips:
        md.append(
            f"| {c['clip_index']} | `{c['scene_id']}` | `{c['workflow_role']}` | "
            f"`{c.get('shot_size')}` | `{c.get('camera_angle')}` | `{c.get('camera_movement')}` | "
            f"`{c.get('transition_style') if c.get('transition_mode') == 'NEW_SCENE_REESTABLISH' else 'same_scene'}` | "
            f"{str(c.get('camera') or '').replace('|', '/')} |"
        )
    EVID.joinpath("e2e1_cinematic_dryrun.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"DRYRUN OK: clips={len(clips)} sizes={dict(sizes)} angles={dict(angles)} moves={dict(moves)} discord_delta={d_after - d_before}", flush=True)
    assert len(moves) >= 3 or len(sizes) >= 3, f"Insufficient diversity: sizes={sizes} moves={moves}"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
