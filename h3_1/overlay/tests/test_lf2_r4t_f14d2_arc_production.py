"""LF2-R4T-F14-D2 -- real, executable DialogueArc production tests.

Drives the real durable state machine (materialize_dialogue_arc, the SAME
advance_continuation_after_approval/materialize_next_continuation_clip D1/D1R
already own, unmodified) and the real HTTP approve-and-continue /
reject-and-retry routes -- reusing the exact disposable-app, real-reference-
media, and simulated-render-completion fixtures already proven in
test_lf2_r4t_f14d1r_http_continuation_persistence.py and
test_lf2_r4t_f14d1r_rejected_middle_segment.py. materialize_dialogue_arc is
called directly (bypassing a real LLM), exactly how D1's own tests call
materialize_dialogue_continuation directly -- the "one creative arc-planning
call" that would normally produce this content is not itself under test
here (no local LLM server is reachable in this environment; see the D2
acceptance report for the real-Qwen soak attempt).
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_lf2_r4t_f14d1_dialogue_continuation_live import (
    _approve,
    _seed_episode,
    _seed_segment1_candidate,
)
from test_lf2_r4t_f14d1r_rejected_middle_segment import (
    _install_real_reference_media,
    _make_app_with_real_reference_media,
    _no_llm_no_render,
    _simulate_render_completion,
)

from h3_studio.db.models import (
    Candidate,
    Clip,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
)
from h3_studio.production.dialogue_arc import (
    DialogueArcSemanticPoint,
    DialogueArcTurn,
    build_dialogue_arc_plan,
)
from h3_studio.production.dialogue_continuation import materialize_dialogue_arc


def _materialize_arc(
    application, *, project_id, episode_id, beat_id, clip1_id, turns, points=(), continuation_id=None,
    relationship_progression="",
):
    continuation_id = continuation_id or f"arc-{uuid.uuid4().hex[:12]}"
    arc = build_dialogue_arc_plan(
        continuation_id=continuation_id,
        participants=tuple(dict.fromkeys(turn.speaker_key for turn in turns)),
        turns=turns,
        must_complete_points=points,
        relationship_progression=relationship_progression,
        effective_new_footage_sec=4.25,
    )
    with application.state.session_factory() as session:
        record = materialize_dialogue_arc(
            session,
            project_id=project_id, episode_id=episode_id, beat_id=beat_id,
            dramatic_unit_id="unit-arc",
            arc_plan=arc,
            accepted_clip_count=0, beat_max_clip_budget=4,
        )
        first_segment = session.scalar(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.plan_id == record.id,
                DialogueContinuationSegmentRecord.segment_index == 1,
            )
        )
        first_segment.clip_id = clip1_id
        session.commit()
        plan_id = record.id
    return plan_id, arc


def test_two_speaker_three_clip_arc_end_to_end(tmp_path: Path, monkeypatch) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Why did you not tell me?", semantic_point_id="p1"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was afraid you would blame yourself.", semantic_point_id="p2"),
        DialogueArcTurn(order=3, speaker_key="s2", text="I should have told you sooner."),
    )
    points = (
        DialogueArcSemanticPoint(point_id="p1", description="Luca confronts Alberto", mandatory=True),
        DialogueArcSemanticPoint(point_id="p2", description="Alberto explains", mandatory=True),
    )
    plan_id, arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns, points=points,
    )
    assert arc.segment_count == 3, "fixture expects a 3-Clip arc"

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    with TestClient(application) as client:
        result1 = _approve(client, cand1_id)
        assert result1.get("auto_next_status") == "SUBMITTED", result1
        assert call_count["n"] == 0

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "ACTIVE"
            assert plan.current_segment_index == 2
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            seg2_clip_id = segments[1].clip_id
            cand2 = session.scalar(select(Candidate).where(Candidate.clip_id == seg2_clip_id))
            assert cand2 is not None
            spec2 = cand2.clip_spec_json
            texts2 = [t.get("text") for t in (spec2.get("dialogue_turns") or [])]
            assert texts2 == ["I was afraid you would blame yourself."]
            assert texts2[0] not in ["Why did you not tell me?"]
            cand2_id = cand2.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand2_id, clip_id=seg2_clip_id)
        result2 = _approve(client, cand2_id)
        assert result2.get("auto_next_status") == "SUBMITTED", result2
        assert call_count["n"] == 0

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.current_segment_index == 3
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            assert segments[1].approved_candidate_id == cand2_id
            assert segments[2].previous_canonical_candidate_id == cand2_id
            seg3_clip_id = segments[2].clip_id
            cand3 = session.scalar(select(Candidate).where(Candidate.clip_id == seg3_clip_id))
            assert cand3 is not None
            spec3 = cand3.clip_spec_json
            texts3 = [t.get("text") for t in (spec3.get("dialogue_turns") or [])]
            assert texts3 == ["I should have told you sooner."]
            assert "Why did you not tell me?" not in str(spec3)
            assert "I was afraid you would blame yourself." not in str(spec3)
            cand3_id = cand3.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand3_id, clip_id=seg3_clip_id)
        result3 = _approve(client, cand3_id)
        assert result3.get("candidate_status") == "APPROVED", result3

    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan.status == "COMPLETED"
        # A single arc-planning call produced all 3 segments -- zero fresh
        # full LLM calls for segments 2/3. The single call the stub
        # recorded happens AFTER segment 3 (final), when auto-next
        # legitimately moves to preparing a genuinely new, non-continuation
        # Clip -- correctly outside D2's zero-LLM-call scope, exactly like
        # D1R's equivalent finding.
        assert call_count["n"] == 1


def test_multi_turn_multi_speaker_order_and_bindings_preserved(tmp_path: Path) -> None:
    """4 turns (A1 B1 A2 B2) segmented across Clips -- turn order and
    speaker binding survive, no duplication, no future-turn leak."""
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Do you remember that night?"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I try not to."),
        DialogueArcTurn(order=3, speaker_key="s1", text="I think about it every day."),
        DialogueArcTurn(order=4, speaker_key="s2", text="Then let's talk about it now."),
    )
    plan_id, _arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns,
    )
    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        segments = session.scalars(
            select(DialogueContinuationSegmentRecord)
            .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
            .order_by(DialogueContinuationSegmentRecord.segment_index)
        ).all()
        from h3_studio.production.dialogue_continuation import continuation_dialogue_turns

        all_turns: list[dict] = []
        for segment in segments:
            all_turns.extend(continuation_dialogue_turns(segment, plan=plan))

    assert [t["text"] for t in all_turns] == [turn.text for turn in turns]
    assert [t["speaker_key"] for t in all_turns] == [turn.speaker_key for turn in turns]
    seen = set()
    for t in all_turns:
        assert t["text"] not in seen, "DUPLICATE_TURN_COUNT: turn appeared more than once"
        seen.add(t["text"])


def test_a_to_b_to_a_durable_materialization_with_segment_scoped_ending(tmp_path: Path, monkeypatch) -> None:
    """LF2-R4T-F15-G producer->persistence->consumer proof for the exact
    V4 A_TO_B_TO_A shape, through the real HTTP approve/materialize chain
    (not just structural Arc validation): full Arc persists distinct from
    the current segment; segment_count > 0; each materialized Clip's
    expected_first_speaker/expected_last_speaker come from THAT segment's
    own turn (never copied from the previous Clip -- P0-A-3); segment 2
    materializes with zero LLM calls (never Qwen-rewritten); full Arc
    speaker order survives as A, B, A end to end."""
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Why did you not tell me?"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was afraid you would blame yourself."),
        DialogueArcTurn(order=3, speaker_key="s1", text="I understand that now."),
    )
    plan_id, arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns,
    )
    assert arc.segment_count > 0
    assert [t.speaker_key for t in turns] == ["s1", "s2", "s1"], "fixture must be genuine A-B-A"

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    with TestClient(application) as client:
        result1 = _approve(client, cand1_id)
        assert result1.get("auto_next_status") == "SUBMITTED", result1
        assert call_count["n"] == 0, "segment 2 must materialize with zero LLM calls"

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            # Full Arc authority survives Candidate creation/approval,
            # distinct from and unmutated by current-segment progression.
            assert len(plan.allocation_json["dialogue_arc"]["segments"]) == arc.segment_count
            assert [
                t["speaker_key"] for t in plan.allocation_json["dialogue_arc"]["turns"]
            ] == ["s1", "s2", "s1"]
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            seg2_clip_id = segments[1].clip_id
            clip2 = session.get(Clip, seg2_clip_id)
            # P0-A-3: this Clip's own expected speaker boundary must come
            # from segment 2's own turn ("s2"), never copied from segment
            # 1's Clip ("s1").
            assert clip2.expected_first_speaker == "s2"
            assert clip2.expected_last_speaker == "s2"
            cand2 = session.scalar(select(Candidate).where(Candidate.clip_id == seg2_clip_id))
            cand2_id = cand2.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand2_id, clip_id=seg2_clip_id)
        result2 = _approve(client, cand2_id)
        assert result2.get("auto_next_status") == "SUBMITTED", result2
        assert call_count["n"] == 0, "segment 3 must also materialize with zero LLM calls"

        with application.state.session_factory() as session:
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            seg3_clip_id = segments[2].clip_id
            clip3 = session.get(Clip, seg3_clip_id)
            # Speaker returns to "s1" for the final A-B-A turn -- proves
            # this isn't just copied from segment 2 either.
            assert clip3.expected_first_speaker == "s1"
            assert clip3.expected_last_speaker == "s1"

    # Full Arc speaker order, read back independently, remains A, B, A.
    assert [t.speaker_key for t in arc.turns] == ["s1", "s2", "s1"]


def test_rejected_middle_arc_segment(tmp_path: Path, monkeypatch) -> None:
    """The D1R rejected-middle-segment safety case, repeated inside a real
    multi-turn arc: reject, reroll, approve, advance exactly once, complete."""
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Why did you not tell me?", semantic_point_id="p1"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was afraid you would blame yourself.", semantic_point_id="p2"),
        DialogueArcTurn(order=3, speaker_key="s2", text="I should have told you sooner."),
    )
    points = (
        DialogueArcSemanticPoint(point_id="p1", description="confront", mandatory=True),
        DialogueArcSemanticPoint(point_id="p2", description="explain", mandatory=True),
    )
    plan_id, arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns, points=points,
    )
    assert arc.segment_count == 3

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    with TestClient(application) as client:
        _approve(client, cand1_id)

        with application.state.session_factory() as session:
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            seg2_clip_id = segments[1].clip_id
            cand_a = session.scalar(select(Candidate).where(Candidate.clip_id == seg2_clip_id))
            cand_a_id = cand_a.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand_a_id, clip_id=seg2_clip_id)

        reject_response = client.post(
            f"/api/v1/review/candidates/{cand_a_id}/reject-and-retry",
            json={"reasons": ["QUALITY_ISSUE"], "review_notes": "not usable"},
        )
        assert reject_response.status_code == 200, reject_response.text

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "ACTIVE"
            assert plan.current_segment_index == 2
            segment2 = session.scalar(
                select(DialogueContinuationSegmentRecord).where(
                    DialogueContinuationSegmentRecord.plan_id == plan_id,
                    DialogueContinuationSegmentRecord.segment_index == 2,
                )
            )
            assert segment2.approved_candidate_id is None
            candidate_a = session.get(Candidate, cand_a_id)
            assert candidate_a.status.value == "REJECTED"

            candidates_on_clip2 = session.scalars(
                select(Candidate).where(Candidate.clip_id == seg2_clip_id)
            ).all()
            assert len(candidates_on_clip2) == 2
            cand_b = next(c for c in candidates_on_clip2 if c.id != cand_a_id)
            cand_b_id = cand_b.id
            spec_b = cand_b.clip_spec_json
            texts_b = [t.get("text") for t in (spec_b.get("dialogue_turns") or [])]
            assert texts_b == ["I was afraid you would blame yourself."]

        assert call_count["n"] == 0

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand_b_id, clip_id=seg2_clip_id)
        result2 = _approve(client, cand_b_id)
        assert result2.get("auto_next_status") == "SUBMITTED", result2

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.current_segment_index == 3
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            assert segments[1].approved_candidate_id == cand_b_id
            assert segments[2].previous_canonical_candidate_id == cand_b_id
            seg3_clip_id = segments[2].clip_id
            cand3 = session.scalar(select(Candidate).where(Candidate.clip_id == seg3_clip_id))
            cand3_id = cand3.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand3_id, clip_id=seg3_clip_id)
        _approve(client, cand3_id)

    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan.status == "COMPLETED"


def test_arc_exit_block_and_unblock(tmp_path: Path) -> None:
    from h3_studio.db.models import Beat as BeatModel
    from h3_studio.db.models import Episode as EpisodeModel
    from h3_studio.production.dialogue_continuation import advance_continuation_after_approval
    from h3_studio.story.authority_service import StoryExecutionAuthority

    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="One line to open this."),
        DialogueArcTurn(order=2, speaker_key="s2", text="Another line to close this."),
    )
    plan_id, _arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns,
    )

    with TestClient(application) as client:
        result = _approve(client, cand1_id, exit_condition_met=True)
        assert result.get("candidate_status") == "APPROVED"

    with application.state.session_factory() as session:
        episode = session.get(EpisodeModel, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan_view = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True,
        )
        assert plan_view.exit_eligible is False
        assert "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION" in plan_view.codes

    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        segments = session.scalars(
            select(DialogueContinuationSegmentRecord)
            .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
            .order_by(DialogueContinuationSegmentRecord.segment_index)
        ).all()
        segment2 = segments[1]
        cand2 = Candidate(clip_id=segment2.clip_id or clip1_id, candidate_number=2)
        session.add(cand2)
        session.flush()
        result = advance_continuation_after_approval(session, plan, segment=segment2, candidate_id=cand2.id)
        assert result is None
        session.commit()

    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan.status == "COMPLETED"
        episode = session.get(EpisodeModel, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan_view = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True,
        )
        assert "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION" not in plan_view.codes


def test_mistaken_belief_arc_never_leaks_into_canonical_relationship_state(tmp_path: Path) -> None:
    """sec.19/20/36-37: an arc's PLANNED relationship_progression, and a
    turn expressing one character's mistaken/second-hand belief, must never
    become canonical/current state merely by being planned -- only an
    APPROVED segment's own actual_ending_state (set by the existing,
    unchanged D1 approval path) is canonical, and it is never seeded from
    the arc's planned text."""
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(
            order=1, speaker_key="s2", text="Marco told me you can see ghosts.",
            subtext="Alberto repeats what he was told -- he has not verified it himself.",
        ),
        DialogueArcTurn(order=2, speaker_key="s1", text="That is not something I ever said to Marco."),
    )
    plan_id, _arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns,
        continuation_id="arc-belief",
        relationship_progression="Alberto's trust in secondhand claims is tested.",
    )

    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan.allocation_json["dialogue_arc"]["turns"][0]["text"] == "Marco told me you can see ghosts."

    with TestClient(application) as client:
        result = _approve(client, cand1_id, exit_condition_met=False)
        assert result.get("candidate_status") == "APPROVED"

    with application.state.session_factory() as session:
        clip1 = session.get(Clip, clip1_id)
        actual_ending = clip1.actual_ending_state_json or {}
        # The planned relationship_progression text must never leak
        # verbatim into approved canonical actual_ending_state -- that
        # field is sourced from the human review/approval evidence path
        # (unchanged by D2), never from arc plan content.
        assert "Alberto's trust in secondhand claims is tested." not in str(actual_ending)
        # The planned progression text IS durably persisted (it is real arc
        # content, not lost) -- it simply lives only in the plan's PLANNED
        # arc data, never in canonical actual_ending_state.
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert (
            plan.allocation_json["dialogue_arc"]["relationship_progression"]
            == "Alberto's trust in secondhand claims is tested."
        )
