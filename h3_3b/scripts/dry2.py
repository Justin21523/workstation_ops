exec(open("/mnt/c/ai_projects/workstation_ops/h3_3b/scripts/dry.py").read().split("with TestClient")[0])
import sqlite3, uuid
from sqlalchemy import select
from h3_studio.db.models import Candidate
from h3_studio.production import candidate_retry as cr
from h3_studio.api.routes import planning

def show(cid):
    db = sqlite3.connect(f"{W}/dry/project.db")
    snap, q, prompt = db.execute("select workflow_snapshot_json, qc_review_json, final_prompt from candidates where id=?", (cid.replace("-", ""),)).fetchone()
    snap, q = json.loads(snap), json.loads(q)
    api_ = snap["api_prompt"]
    print("  node132", api_["132"]["inputs"]["value"], "geometry", snap["metadata"]["runtime_geometry"].get("output_frames"))
    print("  refs", {k: api_[str(v[0])]["inputs"] for k, v in api_["136"]["inputs"].items() if k.startswith(("ref_images.", "ref_audios."))})
    print("  profile", q.get("prompt_profile"), "cuts", (q.get("v31") or {}).get("cuts"))
    return prompt

from h3_studio.workflows.injector import WorkflowInjector
_orig_build = WorkflowInjector.build
def _b(self, *a, **k):
    try:
        return _orig_build(self, *a, **k)
    except Exception as exc:
        print("INJECT", type(exc).__name__, exc)
        raise
WorkflowInjector.build = _b
app = create_app()
with TestClient(app) as api:
    lab.setup_registry(api)
    made = lab.new_episode(api, "H3-3b dry run 2")
    lab.switch(api, made["episode_id"])
    r = lab.prepare(api, made["clip_ids"][0], lab.spec([("s2", "I saved this spot just for us."), ("s1", "You really waited here the whole afternoon?")]), 91002, "dry")
    print("D3", r.status_code, r.text[:600])
    if r.status_code == 202:
        print(show(r.json()["candidate_id"]))
    made = lab.new_episode(api, "H3-3b dry empty")
    lab.switch(api, made["episode_id"], scene_id="harbor_empty")
    r = lab.prepare(api, made["clip_ids"][0], lab.spec([], blocking=False, actions="Water moves along the quay.", ending_state="The harbor rests in evening light."), 91003, "dry")
    print("D5", r.status_code, r.text[:900])
    if r.status_code == 202:
        print(show(r.json()["candidate_id"]))
    # D6: frozen EP7 candidate reroll preparation, before and after recompile (never submitted)
    src = sqlite3.connect(f"{W}/dry/project.db")
    row = src.execute("""select ca.id, cl.id from candidates ca join clips cl on cl.id=ca.clip_id join episodes e on e.id=cl.episode_id
        where e.episode_number=7 and ca.rendered_at is not null and cl.canonical_candidate_id is null order by ca.rendered_at desc limit 1""").fetchone()
    print("EP7 parent", row)
    def reroll(label):
        with app.state.session_factory() as session:
            try:
                prepared = cr.prepare_frozen_candidate_retry(session, planning._workflow_injector(type("Q", (), {"app": app})()),
                    cr.FrozenCandidateRetryRequest(parent_candidate_id=uuid.UUID(row[0]), seed=91010 + len(label), retry_action=cr.RetryAction.REROLL))
                cid = getattr(prepared, "candidate_id", None) or prepared.candidate.id
                print(label, "OK", cid)
                session.commit()
                return str(cid)
            except Exception as exc:
                print(label, "FAIL", type(exc).__name__, str(exc)[:900])
    first = reroll("reroll-off")
    if first:
        show(first)
        import h3_studio.production.candidate_lifecycle as life
        with app.state.session_factory() as session:
            life.start_fresh_production_attempt(session, uuid.UUID(row[1]))
    r = api.post(f"/api/v1/clips/{uuid.UUID(row[1])}/recompile-prompt", json={"scene_id": "harbor"})
    print("recompile", r.status_code, r.text[:400])
    second = reroll("reroll-v31")
    if second:
        show(second)
