import json, sys
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts")
from live_lib import *
import prepare_stage2a_episodes as base
SCRIPT = """Scene 1: Harbor stone pier at dawn. Luca and Alberto stand side by side watching the fishing boats come in.

LUCA: Look, the boats are finally back!
ALBERTO: About time, I am starving.
"""
guard("start")
assert discord_count() == BASELINE
ep = base.api("POST", f"/studio/projects/{base.PROJECT_ID}/episodes", {"title": "M14-5 QC gate live acceptance (test, archived after)", "target_runtime_sec": 15,
      "bible": {"title": "M14-5 QC gate live acceptance", "target_runtime_sec": 15}, "settings": {"automation_mode": "MANUAL", "test_run": True}})
ep_id = ep["id"]
h3_test_flag.arm(240, episode_ids=[ep_id], note="m14_5_qc_gate_live")      # flag + settings_json.test_run=true, both set before anything else
log(f"[CREATED] episode {ep_id} settings={ep.get('settings')}  flag={h3_test_flag._read_active()}")
save({"episode_id": ep_id, "baseline": BASELINE})
guard("episode_created")
try:
    base.switch_llm("q6")
    res = base.api("POST", f"/planning/episodes/{ep_id}/ingest-script", {"raw_script": SCRIPT, "auto_expand_turns": True, "dry_run": False})
finally:
    base.switch_llm("iq3s")
first_scene = res["registered_scenes"][0]["scene_id"]
base.api("PUT", f"/episodes/{ep_id}/prompt-compiler", {"prompt_compiler": "v3", "default_scene_id": first_scene, "options": {
    "switch_mode": "short", "same_speaker_context_mode": "short", "auto_reroll": False, "empty_style": "positive", "lead_style": "budget", "trim_continuation": True}})
json.dump(res, open(f"{EV}/ingest.json", "w"), indent=1, ensure_ascii=False)
log(f"[INGESTED] clips={res['expanded_clips_count']} issues={res['validation']['issues']} roles={[(c['clip_index'], c['workflow_role']) for c in res['clips']]}")
guard("ingested")
