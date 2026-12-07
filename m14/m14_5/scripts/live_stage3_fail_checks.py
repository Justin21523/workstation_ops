import json, subprocess, sys, shutil
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts")
from live_lib import *
import run_closure_render as rcr
st = load(); c1 = st["clip1"]; cid = c1["candidate_id"]; hexid = cid.replace("-", ""); cl = rcr.ApiClient(); out = {}
QC = "/mnt/c/ai_projects/agent_work/h3_qc"; env = {**os.environ, "CUDA_VISIBLE_DEVICES": ""}
guard("stage3 start")
# 1. real text QC (CPU) -> keep a copy, then overwrite the candidate's QC slot with the deliberately wrong --expected result
subprocess.run(["/mnt/c/ai_tools/agent/h3-dialogue-qc", cid], check=True, env=env, timeout=1800, capture_output=True)
shutil.copy(f"{QC}/{hexid}.json", f"{EV}/clip1_real_qc.json"); real = json.load(open(f"{EV}/clip1_real_qc.json")); out["real_qc_verdict"] = real.get("verdict"); log(f"real QC verdict={real.get('verdict')} cer={real.get('cer')}")
video = real["video"]
wrong = subprocess.run(["/mnt/c/ai_tools/agent/h3-dialogue-qc", "--file", video, "--expected", "The submarine launched yesterday at midnight.", "--json"], capture_output=True, text=True, env=env, timeout=1800, check=True).stdout.strip().splitlines()[-1]
fail = json.loads(wrong); fail.update({"candidate_id": cid, "label": "M14-5 deliberately wrong --expected", "status": "REVIEW_PENDING"}); out["wrong_expected_verdict"] = fail["verdict"]
assert fail["verdict"].upper().startswith("FAIL"), fail
json.dump(fail, open(f"{QC}/{hexid}.json", "w"), ensure_ascii=False, indent=1); json.dump(fail, open(f"{EV}/clip1_wrong_expected_qc.json", "w"), ensure_ascii=False, indent=1)
log(f"wrong --expected verdict={fail['verdict']} cer={fail['cer']}"); guard("qc")
# approve body (as the closure script)
ing = json.load(open(f"{EV}/ingest.json")); clip = ing["clips"][0]; turns = clip["dialogue_turns"]
detail = cl.request("GET", f"/review/candidates/{cid}/detail"); cl.request("PATCH", f"/planning/clips/{detail['clip_id']}", {"expected_first_speaker": turns[0]["speaker_key"], "expected_last_speaker": turns[-1]["speaker_key"]})
draft = cl.request("GET", f"/review/candidates/{cid}/approval-draft")
body = {"actual_ending_state": draft["proposed_actual_ending_state"], "actual_first_speaker": turns[0]["speaker_key"], "actual_last_speaker": turns[-1]["speaker_key"], "checklist": {k: True for k in draft["checklist"]},
        "ending_confirmation": "MATCHES_PLANNED", "confirmed_event_ids": [], "exit_condition_met": False, "confirmed_memory_deltas": [], "confirmed_memory_proposal_ids": []}
json.dump(body, open(f"{EV}/approve_body_clip1.json", "w"), indent=1)
def post(extra):
    try: return 200, cl.request("POST", f"/review/candidates/{cid}/approve", {**body, **extra})
    except RuntimeError as e:
        s = str(e); code = int(s.split()[1]); return code, s
# 2. API approve -> 409
code, msg = post({}); out["api_plain"] = {"status": code, "body": msg if code != 200 else "approved!"}; log(f"[1] API approve -> {code} {str(msg)[:200]}")
assert code == 409 and "QC_GATE_BLOCKED" in str(msg), out
# 3. Discord / Autopilot program paths -> blocked
py = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/.venv/bin/python"; out["paths"] = []
for src, extra in (("discord", []), ("discord", ["force"]), ("AUTOPILOT", [])):
    r = subprocess.run([py, "-I", f"{os.path.dirname(os.path.abspath(__file__))}/live_discord_path.py", cid, src, *extra], capture_output=True, text=True, timeout=120)
    line = (r.stdout.strip().splitlines() or [r.stderr[-300:]])[-1]; out["paths"].append(json.loads(line)); log(f"[2] direct execute_review_command {src} {extra}: {line}")
    assert '"BLOCKED"' in line, line
assert out["paths"][0]["message"].startswith("QC 未通過：") and out["paths"][0]["message"].endswith("，請重抽或到網頁 force 核准")
# 4. blank force reasons -> refused
out["blank_force"] = []
for reason in ("", "   \t "):
    code, msg = post({"force": True, "force_reason": reason}); out["blank_force"].append({"force_reason": repr(reason), "status": code, "body": str(msg)[:200]}); log(f"[3] force with reason {reason!r} -> {code}")
    assert code in (400, 409)
st_now = cl.request("GET", f"/review/candidates/{cid}/detail")["status"]; out["status_after_blocked_attempts"] = st_now; log(f"candidate status after blocked attempts: {st_now}")
assert st_now != "APPROVED"; json.dump(out, open(f"{EV}/stage3_fail_checks.json", "w"), indent=1, ensure_ascii=False); guard("stage3 done")
