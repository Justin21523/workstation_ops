"""P12.14: offline pilot tooling (payload builder + read-only inspector), tested against the REAL Studio DB schema and state machine."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.orm import sessionmaker
from test_dialogue_durable_resume import _create_candidate_for_clip, _create_clip_and_candidate, _create_sqlite_engine, _seed_hierarchy

from h3_studio.domain.enums import CandidateStatus
from h3_studio.planning.creative_dialogue_director import compile_director_proposal, materialize_director_plan
from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel
from h3_studio.production.dialogue_continuation import advance_continuation_after_approval, current_continuation_segment, materialize_next_continuation_clip

ROOT = Path(__file__).resolve().parents[2]
PILOT = json.loads((ROOT / "docs/p12_14/examples/pilot2_proposal_example.json").read_text())


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "backend/scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pilot_example_is_exactly_two_clips_with_a_real_handoff():
    from h3_studio.planning.creative_dialogue_director import CreativeDialogueProposal

    res = compile_director_proposal(CreativeDialogueProposal.model_validate(PILOT), continuation_id="pilot", duration_model=AdaptiveSpeechDurationModel())
    assert res.ok and res.arc_plan.segment_count == 2
    assert [t.speaker_key for t in res.arc_plan.segments[0].turns] == ["luca", "alberto"]      # handoff inside Clip 1
    assert [t["workflow"] for t in res.timing_records] == ["START", "CONTINUE_22_22"]
    assert all(r["timing_margin_sec"] >= 0.30 for r in res.timing_records)


def test_payload_builder_binds_arc_and_is_fail_closed(tmp_path):
    mod = _load("p12_14_pilot_build_payload")
    resp = {"clip_spec": {"dialogue_turns": [], "note": "from the ordinary planner"}}
    kw = dict(clip_id="c1", seed=7, output_prefix="o", latent_prefix="l", first_clip="START", headroom="STANDARD", reference_preset_id="rp1")
    payload, sidecar, errors = mod.build(resp, PILOT, **kw)
    assert not errors and payload["dialogue_arc_plan"]["segments"][1]["turns"][0]["text"] == "Then show me the boat."
    assert payload["spec"] == resp["clip_spec"] and payload["production_command_key"].endswith(":seg1") and sidecar["speculative_future"]["status"] == "SPECULATIVE_NOT_CANON"
    assert mod.build(resp, PILOT, **{**kw, "reference_preset_id": None})[2]             # no reference source -> rejected
    bad = {**PILOT, "turns": [PILOT["turns"][0], {"speaker_key": "ghost", "text": "boo"}]}
    assert mod.build(resp, bad, **kw)[2]
    assert mod.build({}, PILOT, **kw)[2] == ["PLAN_RESPONSE_HAS_NO_CLIP_SPEC"]
    out, side = tmp_path / "p.json", tmp_path / "s.json"
    args = ["--plan-response", str(tmp_path / "r.json"), "--proposal", str(tmp_path / "pp.json"), "--clip-id", "c1", "--seed", "7", "--output-prefix", "o", "--latent-prefix", "l",
            "--reference-preset-id", "rp1", "--out", str(out), "--sidecar-out", str(side)]
    (tmp_path / "r.json").write_text(json.dumps(resp)); (tmp_path / "pp.json").write_text(json.dumps(PILOT))
    assert mod.main(args) == 0 and out.exists() and side.exists()
    assert mod.main(args) == 2                                                          # never overwrites


def test_inspector_is_read_only_and_reports_classification(tmp_path):
    from h3_studio.planning.creative_dialogue_director import CreativeDialogueProposal

    db = tmp_path / "ins.db"
    engine = _create_sqlite_engine(db)
    res = compile_director_proposal(CreativeDialogueProposal.model_validate(PILOT), continuation_id="ins-1", duration_model=AdaptiveSpeechDurationModel())
    with sessionmaker(bind=engine)() as session:
        project, episode, beat, profile = _seed_hierarchy(session, slug="p1214-ins")
        plan = materialize_director_plan(session, res, project_id=project.id, episode_id=episode.id, beat_id=beat.id, dramatic_unit_id="u", accepted_clip_count=0, beat_max_clip_budget=6)
        clip1, cand1 = _create_clip_and_candidate(session, beat, profile, clip_index=1, status=CandidateStatus.APPROVED, actual_ending_state={"marker": "END1"})
        seg1 = current_continuation_segment(session, plan)
        seg1.clip_id = clip1.id
        seg2 = advance_continuation_after_approval(session, plan, segment=seg1, candidate_id=cand1.id)
        clip2 = materialize_next_continuation_clip(session, current_clip=clip1, segment=seg2)
        seg2.clip_id = clip2.id
        _create_candidate_for_clip(session, clip2, profile, candidate_number=1, status=CandidateStatus.REJECTED, actual_ending_state={"marker": "REJECTED_END"})
        session.commit()
    engine.dispose()
    before = db.read_bytes()
    mod = _load("p12_14_pilot_inspect")
    out = tmp_path / "rep.json"
    assert mod.main(["--db", str(db), "--continuation-id", "ins-1", "--out", str(out)]) == 0
    assert db.read_bytes() == before                                                   # strictly read-only
    rep = json.loads(out.read_text())
    assert rep["ok"] and rep["segment_count"] == 2 and rep["current_segment_index"] == 2
    s1, s2 = rep["segments"]
    assert s1["classification"] == "APPROVED_CANONICAL" and s2["classification"] == "IN_PROGRESS"
    assert s2["rejected_evidence_only"] and "REJECTED_END" not in json.dumps(s2["draft_basis_from_approved_prev"])
    assert s2["draft_basis_from_approved_prev"]["actual_ending_state"] == {"marker": "END1"}
    assert [t[1] for t in s1["persisted_turns"]] == ["Where were you?", "Out. Fishing."]
