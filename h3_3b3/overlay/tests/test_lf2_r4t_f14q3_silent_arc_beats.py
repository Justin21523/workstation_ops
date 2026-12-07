"""LF2-R4T-F14-Q3 -- first-class full silent/reaction Arc beats.

Reuses the exact real-DB, real-HTTP-approval fixture pattern already proven
in test_lf2_r4t_f14d2_arc_production.py -- a silent Arc beat runs through
the SAME durable D1/D2 state machine, never a second one. Covers: end-to-end
materialization/approval with a silent segment in the middle, reject/reroll
on a silent segment (mirrors D1R's rejected-middle invariant exactly),
active-Arc EXIT block while a silent segment is current, no fake dialogue
text, and identity/idempotency across two silent segments (same empty text,
different creative content).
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
from test_lf2_r4t_f14d2_arc_production import _materialize_arc

from h3_studio.db.models import (
    Candidate,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
)
from h3_studio.production.dialogue_arc import DialogueArcSilentBeat, DialogueArcTurn


def _mark_silent_speech_qc_clean(application, candidate_id: uuid.UUID) -> None:
    """F8 Section 6's pre-existing SILENT_SPEECH_QC_REQUIRED gate applies to
    every silent Candidate regardless of why it is silent -- a full Q3
    silent Arc beat must satisfy it exactly like any other silent Clip,
    never bypass it. Simulates the completed Whisper QC evidence a real
    speech-adherence check would have written."""
    with application.state.session_factory() as session:
        candidate = session.get(Candidate, candidate_id)
        qc = dict(candidate.qc_review_json or {})
        report = dict(qc.get("candidate_quality_report") or {})
        components = dict(report.get("components") or {})
        components["speech_adherence"] = {"classification": "NO_SPEECH"}
        report["components"] = components
        qc["candidate_quality_report"] = report
        candidate.qc_review_json = qc
        session.commit()


def _turns_with_silent_middle() -> tuple[DialogueArcTurn, ...]:
    return (
        DialogueArcTurn(
            order=1, speaker_key="s1", text="I need to tell you something.",
            semantic_point_id="p1",
            silent_beat_after=DialogueArcSilentBeat(
                micro_objective="Alberto absorbs what was just said before responding.",
                performance_intent="A long, still beat -- Alberto's jaw tightens, eyes drop.",
                listener_behavior="Luca waits, watching Alberto's face, saying nothing.",
                subtext="The silence itself is the confirmation Luca was afraid of.",
                camera_intent="Slow push on Alberto's face, holding the stillness.",
                expected_handoff="Alberto looks up, ready to speak.",
                relationship_delta_target="Trust is tested by how Alberto handles this pause.",
            ),
        ),
        DialogueArcTurn(order=2, speaker_key="s2", text="I already knew.", semantic_point_id="p2"),
    )


def test_silent_segment_end_to_end_no_dialogue_and_runtime_counted(tmp_path: Path, monkeypatch) -> None:
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    plan_id, arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=_turns_with_silent_middle(),
    )
    assert arc.segment_count == 3, "spoken, silent, spoken"
    assert arc.segments[1].is_silent is True
    assert arc.segments[1].turns == ()

    call_count = {"n": 0}
    _no_llm_no_render(monkeypatch, call_count)

    with TestClient(application) as client:
        _approve(client, cand1_id)

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "ACTIVE"
            assert plan.current_segment_index == 2
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            silent_segment = segments[1]
            assert silent_segment.dialogue_text == ""
            seg2_clip_id = silent_segment.clip_id
            cand2 = session.scalar(select(Candidate).where(Candidate.clip_id == seg2_clip_id))
            assert cand2 is not None
            spec2 = cand2.clip_spec_json
            # ClipSpec (the compiled, executable spec persisted here) has no
            # dialogue_mode field of its own -- dialogue_mode lives only on
            # the LLM-facing proposal and is dropped at compile time.
            # Silence is expressed structurally: zero dialogue_turns.
            assert not (spec2.get("dialogue_turns") or [])
            # No fake placeholder text anywhere in the compiled spec.
            for forbidden in ("[silent]", "[reaction]", "(looks away)", "[Pause]", "..."):
                assert forbidden not in str(spec2)
            cand2_id = cand2.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand2_id, clip_id=seg2_clip_id)
        _mark_silent_speech_qc_clean(application, cand2_id)
        result2 = _approve(client, cand2_id)
        assert result2.get("auto_next_status") == "SUBMITTED", result2

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.current_segment_index == 3
            segments = session.scalars(
                select(DialogueContinuationSegmentRecord)
                .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
                .order_by(DialogueContinuationSegmentRecord.segment_index)
            ).all()
            # Approved-ending lineage: segment 3 loads from the APPROVED
            # silent Candidate, not the original spoken segment 1.
            assert segments[2].previous_canonical_candidate_id == cand2_id
            seg3_clip_id = segments[2].clip_id
            cand3 = session.scalar(select(Candidate).where(Candidate.clip_id == seg3_clip_id))
            spec3 = cand3.clip_spec_json
            texts3 = [t.get("text") for t in (spec3.get("dialogue_turns") or [])]
            assert texts3 == ["I already knew."]
            cand3_id = cand3.id

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand3_id, clip_id=seg3_clip_id)
        _approve(client, cand3_id)

    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan.status == "COMPLETED"


def test_silent_segment_reject_reroll_approval_lifecycle(tmp_path: Path, monkeypatch) -> None:
    """Mirrors D1R's rejected-middle invariant exactly, but for a silent
    segment: reject never advances the plan, never leaks as a source;
    reroll stays on the same segment/obligation with no dialogue invented;
    approval advances and becomes the real lineage source."""
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    _install_real_reference_media(application, project_id)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    plan_id, arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=_turns_with_silent_middle(),
    )
    assert arc.segments[1].is_silent is True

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
            json={"reasons": ["QUALITY_ISSUE"], "review_notes": "reroll the silent beat"},
        )
        assert reject_response.status_code == 200, reject_response.text

        with application.state.session_factory() as session:
            plan = session.get(DialogueContinuationPlanRecord, plan_id)
            assert plan.status == "ACTIVE"
            assert plan.current_segment_index == 2, "rejection must not advance the plan"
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
            assert len(candidates_on_clip2) == 2, "reroll produced exactly one sibling, no dialogue invented"
            cand_b = next(c for c in candidates_on_clip2 if c.id != cand_a_id)
            cand_b_id = cand_b.id
            spec_b = cand_b.clip_spec_json
            assert not (spec_b.get("dialogue_turns") or [])

        assert call_count["n"] == 0, "reroll of a silent segment must not call the LLM"

        _simulate_render_completion(application, episode_id=episode_id, candidate_id=cand_b_id, clip_id=seg2_clip_id)
        _mark_silent_speech_qc_clean(application, cand_b_id)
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
            # The REROLLED, APPROVED Candidate is the real lineage source --
            # never the rejected one.
            assert segments[1].approved_candidate_id == cand_b_id
            assert segments[2].previous_canonical_candidate_id == cand_b_id


def test_active_arc_with_current_silent_segment_blocks_beat_exit(tmp_path: Path) -> None:
    from h3_studio.db.models import Beat as BeatModel
    from h3_studio.db.models import Episode as EpisodeModel
    from h3_studio.story.authority_service import StoryExecutionAuthority

    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=_turns_with_silent_middle(),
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
        # A mandatory current silent segment inside an ACTIVE Arc is a real
        # unfulfilled obligation -- EXIT stays blocked exactly like a spoken
        # one, never special-cased as zero obligation.
        assert "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION" in plan_view.codes


def test_two_silent_segments_do_not_collide_on_identity_despite_same_empty_text(tmp_path: Path) -> None:
    """LF2-R4T-F14-Q3 sec.16: SHA256("") repeats for every silent segment --
    identity must come from continuation_id + segment_index + plan
    identity, never from the dialogue hash alone."""
    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    turns = (
        DialogueArcTurn(
            order=1, speaker_key="s1", text="First line.",
            silent_beat_after=DialogueArcSilentBeat(micro_objective="First reaction beat."),
        ),
        DialogueArcTurn(
            order=2, speaker_key="s2", text="Second line.",
            silent_beat_after=DialogueArcSilentBeat(micro_objective="Second, different reaction beat."),
        ),
        DialogueArcTurn(order=3, speaker_key="s1", text="Third line."),
    )
    plan_id, arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=turns,
    )
    assert arc.segment_count == 5, "spoken, silent, spoken, silent, spoken"
    silent_segments = [segment for segment in arc.segments if segment.is_silent]
    assert len(silent_segments) == 2
    assert silent_segments[0].micro_objective != silent_segments[1].micro_objective

    with application.state.session_factory() as session:
        segments = session.scalars(
            select(DialogueContinuationSegmentRecord)
            .where(DialogueContinuationSegmentRecord.plan_id == plan_id)
            .order_by(DialogueContinuationSegmentRecord.segment_index)
        ).all()
        silent_records = [segments[1], segments[3]]
        # Same empty text/hash is fine -- distinct identity comes from
        # (plan_id, segment_index), which the DB's own primary key +
        # segment_index already guarantee are unique.
        assert silent_records[0].dialogue_sha256 == silent_records[1].dialogue_sha256 == (
            __import__("hashlib").sha256(b"").hexdigest()
        )
        assert silent_records[0].id != silent_records[1].id
        assert silent_records[0].segment_index != silent_records[1].segment_index


def test_silent_segment_survives_a_fresh_session_round_trip(tmp_path: Path) -> None:
    """LF2-R4T-F14-Q3 sec.14: the durable record must be recoverable after a
    full session close/reopen, not just while the in-memory DialogueArcPlan
    still exists in this process."""
    from h3_studio.production.dialogue_continuation import (
        arc_segment_content,
        continuation_dialogue_turns,
        current_continuation_segment,
    )

    application = _make_app_with_real_reference_media(tmp_path)
    episode_id, beat_id, project_id = _seed_episode(application)
    cand1_id = uuid.uuid4()
    clip1_id = _seed_segment1_candidate(application, cand1_id, episode_id)

    plan_id, _arc = _materialize_arc(
        application, project_id=project_id, episode_id=episode_id, beat_id=beat_id,
        clip1_id=clip1_id, turns=_turns_with_silent_middle(),
    )

    # Fresh, independent session -- simulates a process restart's read path.
    with application.state.session_factory() as session:
        plan = session.get(DialogueContinuationPlanRecord, plan_id)
        assert plan is not None
        plan.current_segment_index = 2
        session.flush()
        segment = current_continuation_segment(session, plan)
        assert segment.segment_index == 2

        arc_segment = arc_segment_content(plan, segment.segment_index)
        assert arc_segment is not None
        assert arc_segment["is_silent"] is True
        assert arc_segment["turns"] == []
        assert arc_segment["micro_objective"]
        assert arc_segment["performance_intent"]

        turns_payload = continuation_dialogue_turns(segment, plan=plan)
        assert turns_payload == ()
        assert segment.dialogue_text == ""
