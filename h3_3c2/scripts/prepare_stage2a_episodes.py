#!/usr/bin/python3
"""H3-3c-2 Stage 2A Step 1a: Ingest E2E-1 & E2E-2 scripts via real H3 API (q6 once -> restore iq3s)."""

from __future__ import annotations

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
EVID = Path("/mnt/c/ai_projects/workstation_ops/h3_3c2/evidence")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 360) -> Any:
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


def switch_llm(profile: str) -> None:
    print(f"[LLM] switching -> {profile} ...", flush=True)
    subprocess.run([AI_LLM, profile], check=True, timeout=600)
    subprocess.run([AI_LLM, "status"], check=True, timeout=60)


def main() -> int:
    d_before = discord_ext_count()
    e2e1_raw = (EVID / "e2e1_script.txt").read_text(encoding="utf-8")
    e2e2_raw = (EVID / "e2e2_dirty_script.txt").read_text(encoding="utf-8")

    # 1. Create both episodes in live H3 Studio and arm h3_test_flag before anything else
    ep1 = api("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
        "title": "H3-3c-2 Stage2A E2E1 The Bottle",
        "target_runtime_sec": 60,
        "bible": {"title": "H3-3c-2 Stage2A E2E1 The Bottle", "target_runtime_sec": 60},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    ep2 = api("POST", f"/studio/projects/{PROJECT_ID}/episodes", {
        "title": "H3-3c-2 Stage2A E2E2 Dirty Stress",
        "target_runtime_sec": 90,
        "bible": {"title": "H3-3c-2 Stage2A E2E2 Dirty Stress", "target_runtime_sec": 90},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    ep1_id, ep2_id = ep1["id"], ep2["id"]
    h3_test_flag.arm(240, episode_ids=[ep1_id, ep2_id], note="h3_3c2_stage2a_live")
    print(f"[CREATED] ep1={ep1_id} ep2={ep2_id} (h3_test_flag armed 240m)", flush=True)

    try:
        switch_llm("q6")
        for label, eid, raw in (("e2e1", ep1_id, e2e1_raw), ("e2e2", ep2_id, e2e2_raw)):
            t0 = time.time()
            res = api("POST", f"/planning/episodes/{eid}/ingest-script", {
                "raw_script": raw,
                "auto_expand_turns": True,
                "dry_run": False,
            })
            # Set explicit v3 options cleanly
            first_scene = res["registered_scenes"][0]["scene_id"]
            api("PUT", f"/episodes/{eid}/prompt-compiler", {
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
            out_path = EVID / f"stage2a_{label}_ingest.json"
            out_path.write_text(json.dumps(res, indent=2, ensure_ascii=False))
            elapsed = round(time.time() - t0, 2)
            print(
                f"[{label.upper()}] ingested in {elapsed}s | scenes={[s['scene_id']+':'+s['status'] for s in res['registered_scenes']]} "
                f"| clips={res['expanded_clips_count']} | issues={res['validation']['issues']}",
                flush=True,
            )
    finally:
        switch_llm("iq3s")

    d_after = discord_ext_count()
    meta = {
        "ep1_id": ep1_id,
        "ep2_id": ep2_id,
        "discord_before": d_before,
        "discord_after": d_after,
        "discord_delta": d_after - d_before,
    }
    (EVID / "stage2a_episodes.json").write_text(json.dumps(meta, indent=2))
    print("[STEP 1A DONE]", json.dumps(meta), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
