import json, sqlite3, sys
sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/m14/m14_5/scripts")
from live_lib import *
import run_closure_render as rcr
st = load(); cid = st["clip1"]["candidate_id"]; cl = rcr.ApiClient(); body = json.load(open(f"{EV}/approve_body_clip1.json")); guard("stage4 start")
r = cl.request("POST", f"/review/candidates/{cid}/approve", {**body, "force": True, "force_reason": "M14-5 live acceptance: deliberately wrong --expected QC record; forcing to verify audit trail"})
log(f"[4] force+reason approve -> OK status={r.get('status') if isinstance(r, dict) else r}")
db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
row = db.execute("select status, output_metadata_json from candidates where id=?", (cid.replace("-", ""),)).fetchone(); gate = json.loads(row[1]).get("qc_gate")
aud = db.execute("select action, source, outcome, detail_json, created_at from operator_audits where resource_id in (?,?)", (cid, cid.replace("-", ""))).fetchall()
res = {"candidate_status": row[0], "qc_gate": gate, "audit_rows": aud}; json.dump(res, open(f"{EV}/stage4_force.json", "w"), indent=1, ensure_ascii=False)
log(f"candidate status={row[0]} qc_gate.forced={gate and gate.get('forced')} audit_rows={len(aud)}")
assert row[0] == "APPROVED" and gate["forced"] and len(aud) == 1 and aud[0][0] == "candidate.approve.qc_force"; guard("stage4 done")
