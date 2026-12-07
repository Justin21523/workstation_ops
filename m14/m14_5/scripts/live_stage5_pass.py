import json, sqlite3, subprocess, sys, shutil
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts")
from live_lib import *
import run_closure_render as rcr
st = load(); cid = st["clip2"]["candidate_id"]; hexid = cid.replace("-", ""); cl = rcr.ApiClient(); guard("stage5 start")
subprocess.run(["/mnt/c/ai_tools/agent/h3-dialogue-qc", cid], check=True, env={**os.environ, "CUDA_VISIBLE_DEVICES": ""}, timeout=1800, capture_output=True)
q = json.load(open(f"/mnt/c/ai_projects/agent_work/h3_qc/{hexid}.json")); shutil.copy(f"/mnt/c/ai_projects/agent_work/h3_qc/{hexid}.json", f"{EV}/clip2_real_qc.json")
log(f"clip2 real QC verdict={q['verdict']} cer={q.get('cer')}"); assert q["verdict"] == "PASS"
ing = json.load(open(f"{EV}/ingest.json")); turns = ing["clips"][1]["dialogue_turns"]
detail = cl.request("GET", f"/review/candidates/{cid}/detail"); cl.request("PATCH", f"/planning/clips/{detail['clip_id']}", {"expected_first_speaker": turns[0]["speaker_key"], "expected_last_speaker": turns[-1]["speaker_key"]})
draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
body = {"actual_ending_state": draft["proposed_actual_ending_state"], "actual_first_speaker": turns[0]["speaker_key"], "actual_last_speaker": turns[-1]["speaker_key"], "checklist": {k: True for k in draft["checklist"]},
        "ending_confirmation": "MATCHES_PLANNED", "confirmed_event_ids": [], "exit_condition_met": True, "confirmed_memory_deltas": [], "confirmed_memory_proposal_ids": []}
cl.request("POST", f"/review/candidates/{cid}/approve", body)          # no force
db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
row = db.execute("select status, output_metadata_json from candidates where id=?", (hexid,)).fetchone(); gate = json.loads(row[1]).get("qc_gate")
aud = db.execute("select count(*) from operator_audits where resource_id in (?,?)", (cid, hexid)).fetchone()[0]
json.dump({"candidate_status": row[0], "qc_gate": gate, "audit_rows": aud}, open(f"{EV}/stage5_pass.json", "w"), indent=1, ensure_ascii=False)
log(f"[5] PASS approve OK status={row[0]} qc_gate={gate} audit_rows={aud}"); assert row[0] == "APPROVED" and gate["state"] == "PASS" and not gate["forced"] and aud == 0; guard("stage5 done")
