#!/usr/bin/python3
"""H3-3c closure step 6c (prepare): one 2-person/same-scene/2-short-line episode via ingest-script (q6 once -> iq3s)."""
from __future__ import annotations
import json, shutil, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/h3_3c2/scripts")
import prepare_stage2a_episodes as base  # reuse api(), switch_llm(), constants
sys.path.insert(0, "/mnt/c/ai_tools/ops/acceptance")
import h3_test_flag

EVID = Path("/mnt/c/ai_projects/workstation_ops/h3_3c_closure/evidence")
FLAG = Path(h3_test_flag.FLAG)
SCRIPT = """Scene 1: Harbor stone pier at dawn. Luca and Alberto stand side by side watching the fishing boats come in.

LUCA: Look, the boats are finally back!
ALBERTO: About time, I am starving.
"""

def db_counts():
    db = sqlite3.connect(f"file:{base.DB_PATH}?mode=ro", uri=True)
    try:
        sent = db.execute("select count(*) from notification_deliveries where channel='discord' and status='SENT'").fetchone()[0]
        msg = db.execute("select count(*) from notification_deliveries where channel='discord' and external_message_id is not null").fetchone()[0]
        return sent, msg
    finally:
        db.close()

def main() -> int:
    sent0, msg0 = db_counts()
    print(f"[BEFORE] discord SENT={sent0} with_message_id={msg0}", flush=True)
    assert msg0 == 671, f"unexpected baseline {msg0}"  # 670 + 1 OPERATIONAL_TEST at 16:30:03Z (Justin, not an episode event)
    # back up then clear the old (expired) flag
    if FLAG.exists():
        bak = EVID / f"test_run.flag.bak_{time.strftime('%Y%m%d_%H%M%S')}"
        shutil.copy2(FLAG, bak); print("[FLAG] backed up ->", bak)
        h3_test_flag.clear()
    ep = base.api("POST", f"/studio/projects/{base.PROJECT_ID}/episodes", {
        "title": "H3-3c closure acceptance (2 people, 2 lines)", "target_runtime_sec": 15,
        "bible": {"title": "H3-3c closure acceptance", "target_runtime_sec": 15},
        "settings": {"automation_mode": "MANUAL", "test_run": True},
    })
    ep_id = ep["id"]
    h3_test_flag.arm(240, episode_ids=[ep_id], note="h3_3c_closure_6c")
    print("[CREATED]", ep_id, flush=True)
    try:
        base.switch_llm("q6")
        res = base.api("POST", f"/planning/episodes/{ep_id}/ingest-script", {"raw_script": SCRIPT, "auto_expand_turns": True, "dry_run": False})
    finally:
        base.switch_llm("iq3s")
    first_scene = res["registered_scenes"][0]["scene_id"]
    base.api("PUT", f"/episodes/{ep_id}/prompt-compiler", {"prompt_compiler": "v3", "default_scene_id": first_scene, "options": {
        "switch_mode": "short", "same_speaker_context_mode": "short", "auto_reroll": False, "empty_style": "positive",
        "lead_style": "budget", "trim_continuation": True}})
    (EVID / "closure_ingest.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
    meta = {"ep1_id": ep_id, "discord_sent_before": sent0, "discord_msgid_before": msg0, "discord_before": msg0}
    (EVID / "closure_episode.json").write_text(json.dumps(meta, indent=2))
    print(f"[INGESTED] clips={res['expanded_clips_count']} issues={res['validation']['issues']} scenes={[s['scene_id']+':'+s['status'] for s in res['registered_scenes']]}", flush=True)
    print([ (c['clip_index'], c['workflow_role'], c.get('dialogue_turns')) for c in res['clips']])
    return 0 if res['validation']['issues'] == [] else 4

if __name__ == "__main__":
    raise SystemExit(main())
