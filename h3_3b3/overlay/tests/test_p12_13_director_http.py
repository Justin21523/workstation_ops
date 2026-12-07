"""P12.13: Cydonia-shaped typed proposal driven through the REAL HTTP approve-and-continue route.

Every approval auto-prepares the next segment's Candidate through the production compiler/validation
boundary (zero LLM calls, no render).  A non-SUBMITTED auto_next_status would expose a compiler/gate
rejection of a director-allocated segment.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_lf2_r4t_f14d1_dialogue_continuation_live import _approve, _seed_episode, _seed_segment1_candidate
from test_lf2_r4t_f14q3_silent_arc_beats import _mark_silent_speech_qc_clean
from test_lf2_r4t_f14d1r_rejected_middle_segment import (
    _install_real_reference_media,
    _make_app_with_real_reference_media,
    _no_llm_no_render,
    _simulate_render_completion,
)

from h3_studio.db.models import Candidate, DialogueContinuationPlanRecord, DialogueContinuationSegmentRecord
from h3_studio.planning.creative_dialogue_director import CreativeDialogueProposal, compile_director_proposal, materialize_director_plan
from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel, VoicePaceConfig
from h3_studio.production.dialogue_reconciliation import reconcile_plan

PROPOSAL = {
    "participants": ["s1", "s2"],
    "turns": [
        {"speaker_key": "s1", "text": "Where were you?", "delivery": "FAST", "semantic_point_id": "p1"},
        {"speaker_key": "s2", "text": "Out. Fishing.", "delivery": "HESITANT", "silent_beat_after": {
            "micro_objective": "Alberto absorbs the accusation", "performance_intent": "he looks away", "listener_behavior": "Luca waits", "camera_intent": "slow push"}},
        {"speaker_key": "s1", "text": "Marco says the boat never left, but Giulia heard the engine at dawn.", "semantic_point_id": "p2"},
        {"speaker_key": "s2", "text": "I was afraid. Yes, together.", "delivery": "SLOW", "semantic_point_id": "p3"},
        {"speaker_key": "s1", "text": "Then we go together."},
    ],
    "must_complete_points": [
        {"point_id": "p1", "description": "confrontation", "mandatory": True},
        {"point_id": "p2", "description": "evidence", "mandatory": True},
        {"point_id": "p3", "description": "confession", "mandatory": True},
    ],
}


def test_director_plan_runs_through_real_http_compiler_boundary(tmp_path: Path, monkeypatch) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    with application.state.session_factory() as session:  # fixture data: this beat legitimately needs 6 Clips
        from h3_studio.db.models import Beat

        beat_row = session.get(Beat, beat_id)
        beat_row.max_clip_budget = 8
        beat_row.target_clip_budget = max(beat_row.target_clip_budget, 6)
        session.commit()
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    proposal = CreativeDialogueProposal.model_validate(PROPOSAL)
    res = compile_director_proposal(proposal, continuation_id="dir-http", duration_model=AdaptiveSpeechDurationModel(VoicePaceConfig()), first_clip_kind="START")
    assert res.ok, res.errors
    arc = res.arc_plan
    with application.state.session_factory() as session:
        record = materialize_director_plan(
            session, res, project_id=project_id, episode_id=episode_id, beat_id=beat_id, dramatic_unit_id="unit-dir",
            accepted_clip_count=0, beat_max_clip_budget=8,
        )
        seg1 = session.scalar(select(DialogueContinuationSegmentRecord).where(
            DialogueContinuationSegmentRecord.plan_id == record.id, DialogueContinuationSegmentRecord.segment_index == 1))
        seg1.clip_id = clip1_id
        session.commit()
        plan_id = record.id

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)
    spec_texts: dict[int, list[str]] = {}
    with TestClient(application) as client:
        cand_id, clip_id = cand1_id, clip1_id
        for idx in range(1, arc.segment_count + 1):
            if arc.segments[idx - 1].is_silent:
                _mark_silent_speech_qc_clean(application, cand_id)
            result = _approve(client, cand_id)
            assert result.get("candidate_status") == "APPROVED", result
            if idx < arc.segment_count:
                assert call_count["n"] == 0, "mid-arc segments must never need an LLM call"
                assert result.get("auto_next_status") == "SUBMITTED", (idx, result)
                with application.state.session_factory() as session:
                    plan = session.get(DialogueContinuationPlanRecord, plan_id)
                    assert plan.current_segment_index == idx + 1
                    rep = reconcile_plan(session, plan)
                    assert rep.ok, rep.violations
                    seg = session.scalar(select(DialogueContinuationSegmentRecord).where(
                        DialogueContinuationSegmentRecord.plan_id == plan_id, DialogueContinuationSegmentRecord.segment_index == idx + 1))
                    assert seg.previous_canonical_candidate_id == cand_id
                    clip_id = seg.clip_id
                    nxt = session.scalar(select(Candidate).where(Candidate.clip_id == clip_id))
                    cand_id = nxt.id
                    spec_texts[idx + 1] = [t.get("text") for t in (nxt.clip_spec_json.get("dialogue_turns") or [])]
                _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand_id, clip_id=clip_id)
    # only AFTER the arc is complete may ordinary planning (the LLM) be consulted again for the next beat step
    assert call_count["n"] <= 1
    with application.state.session_factory() as session:
        assert session.get(DialogueContinuationPlanRecord, plan_id).status == "COMPLETED"
    # the Candidate ClipSpec carries EXACTLY the allocator's planned text for every later segment (silent = no lines)
    for seg in arc.segments[1:]:
        assert spec_texts[seg.segment_index] == [t.text for t in seg.turns], seg.segment_index
