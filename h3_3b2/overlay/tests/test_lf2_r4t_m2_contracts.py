from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.db.models import Act, Beat, Candidate, Clip, Episode, Project, Scene
from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.dialogue_continuation import (
    DialogueContinuationError,
    advance_continuation_after_approval,
    current_continuation_segment,
    materialize_dialogue_continuation,
)
from h3_studio.production.post_render_quality import (
    candidate_quality_report,
    speech_quality,
    temporal_drift_quality,
)
from h3_studio.production.quality_contracts import (
    build_speech_production_envelope,
    dialogue_sha256,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import (
    build_dialogue_split_plan,
    build_dialogue_timing_budget,
)
from h3_studio.production.voice_authority import build_active_speech_bindings
from h3_studio.workflows.injector import ReferenceInjection


def _spec(text: str = "Hello there, friend.") -> ClipSpec:
    return ClipSpec(
        purpose="share one concrete discovery",
        story_intent="the character makes a small honest connection",
        style="warm stylized animation",
        continuity="continuous medium two shot",
        camera="static medium shot",
        actions="Character A gestures naturally while speaking.",
        audio="quiet coastal ambience",
        ending_state="Both characters remain together.",
        bindings=(
            SpeakerBinding(
                speaker_key="speaker-a",
                subject_index=1,
                character_label="Character A",
                subject_id="subject-a",
                entity_id="entity-a",
                audio_slot_index=1,
                picture_slot_indexes=(1,),
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="speaker-a", text=text),),
        first_speaker="speaker-a",
        last_speaker="speaker-a",
    )


def test_speech_envelope_is_pre_llm_and_conservative() -> None:
    envelope = build_speech_production_envelope(
        effective_new_footage_sec=4.25,
        silent_head_sec=0.25,
        silent_tail_sec=0.70,
        speaker_keys=("speaker-a", "speaker-b"),
        speaker_sequence=("speaker-a", "speaker-b"),
        current_dramatic_unit="DEVELOP",
    )
    assert envelope.available_speech_sec == 2.3
    assert envelope.speaker_handoff_count == 1
    assert envelope.recommended_total_words < 7
    assert envelope.current_dramatic_unit == "DEVELOP"


def test_clip5_is_blocked_before_render_and_short_line_passes() -> None:
    long_text = (
        "And then Marco showed us this constellation map that's totally different from the old ones, "
        "and we had to use this new telescope at the observatory, it was so cool, I couldn't stop talking "
        "about it all week, did I tell you about the—"
    )
    assert build_dialogue_timing_budget(_spec(long_text), effective_new_footage_sec=4.25).status == "BLOCK"
    assert build_dialogue_timing_budget(_spec(), effective_new_footage_sec=4.25).status == "PASS"


def test_dialogue_continuation_segments_are_exact_and_ordered(session) -> None:
    project = Project(name="M2", slug=f"m2-{uuid.uuid4()}")
    # LF2-R4T-F14-D1: this test exercises segment ordering/state transitions,
    # not Episode-runtime feasibility -- 20s was an arbitrary placeholder
    # that only happened to pass under the old, purely Clip-count-based
    # static budget check. A generous target_runtime_sec keeps the new
    # EpisodeRuntimeAllocator-based feasibility check (F14-D1) from tripping
    # on a fixture value that was never meant to model real runtime.
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=6000.0)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Unit",
        min_clip_budget=1,
        target_clip_budget=3,
        max_clip_budget=4,
        required_events_json=[],
    )
    session.add_all([project, episode, act, scene, beat])
    session.flush()
    current_clip = Clip(
        episode=episode,
        act_id=act.id,
        scene_id=scene.id,
        beat_id=beat.id,
        clip_index=1,
    )
    approved_candidate = Candidate(clip=current_clip, candidate_number=1)
    session.add_all([current_clip, approved_candidate])
    session.flush()
    split = build_dialogue_split_plan(_spec("One short sentence, then another short sentence."), effective_new_footage_sec=1.75, continuation_id="chain-a")
    record = materialize_dialogue_continuation(
        session,
        project_id=project.id,
        episode_id=episode.id,
        beat_id=beat.id,
        dramatic_unit_id="unit-a",
        split_plan=split,
        accepted_clip_count=0,
        beat_max_clip_budget=4,
    )
    first = current_continuation_segment(session, record)
    assert first.status == "CURRENT"
    assert first.dialogue_sha256 == dialogue_sha256(first.dialogue_text)
    next_segment = advance_continuation_after_approval(
        session, record, segment=first, candidate_id=approved_candidate.id
    )
    assert next_segment is not None
    assert next_segment.status == "CURRENT"
    assert next_segment.previous_canonical_candidate_id is not None


def test_final_segment_approval_rejects_a_different_candidate_on_retry(session) -> None:
    """LF2-R4T-F14-D1R closure finding: unlike every non-final segment (whose
    retry is caught by the segment_index != current_segment_index check,
    since current_segment_index only advances for a non-final segment), the
    FINAL segment never advances current_segment_index -- it stays put once
    COMPLETED. A retry call on it therefore reaches the status check with
    status=="APPROVED" already, which was previously accepted unconditionally
    as an idempotent retry regardless of candidate_id, letting a second
    (potentially rejected) Candidate silently overwrite the approved/
    canonical source after completion. Only a retry with the SAME
    candidate_id may be a no-op; any other candidate_id must be rejected."""
    project = Project(name="M2", slug=f"m2-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=6000.0)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Unit",
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=2,
        required_events_json=[],
    )
    session.add_all([project, episode, act, scene, beat])
    session.flush()
    current_clip = Clip(episode=episode, act_id=act.id, scene_id=scene.id, beat_id=beat.id, clip_index=1)
    approved_candidate = Candidate(clip=current_clip, candidate_number=1)
    other_candidate = Candidate(clip=current_clip, candidate_number=2)
    session.add_all([current_clip, approved_candidate, other_candidate])
    session.flush()
    split = build_dialogue_split_plan(
        _spec("One short sentence, then another short sentence."),
        effective_new_footage_sec=1.75,
        continuation_id="chain-final-retry",
    )
    record = materialize_dialogue_continuation(
        session,
        project_id=project.id,
        episode_id=episode.id,
        beat_id=beat.id,
        dramatic_unit_id="unit-final-retry",
        split_plan=split,
        accepted_clip_count=0,
        beat_max_clip_budget=2,
    )
    # Walk every segment through approval with the same Candidate (a real
    # continuation always advances via distinct Candidates per segment in
    # production, but reusing one here isolates the retry behavior under
    # test to the FINAL segment only, without depending on the exact
    # segment_count build_dialogue_split_plan happens to produce).
    segment = current_continuation_segment(session, record)
    result: object = segment
    while result is not None:
        segment = result
        result = advance_continuation_after_approval(
            session, record, segment=segment, candidate_id=approved_candidate.id
        )
    final_segment = segment
    assert record.status == "COMPLETED"

    # Idempotent retry with the SAME candidate_id is a safe no-op.
    result_again = advance_continuation_after_approval(
        session, record, segment=final_segment, candidate_id=approved_candidate.id
    )
    assert result_again is None

    # A retry with a DIFFERENT candidate_id must never silently substitute
    # the approved source.
    with pytest.raises(DialogueContinuationError, match="DIALOGUE_CONTINUATION_SEGMENT_ALREADY_APPROVED"):
        advance_continuation_after_approval(
            session, record, segment=final_segment, candidate_id=other_candidate.id
        )
    assert final_segment.approved_candidate_id == approved_candidate.id


def test_dialogue_continuation_over_beat_max_requires_replan(session) -> None:
    """F8 Section 21: splitting beyond the Beat max never silently truncates
    or over-submits to H3 — it raises DIALOGUE_REPLAN_REQUIRED so the Local
    LLM is asked for a genuinely shorter rewrite instead."""
    project = Project(name="M2", slug=f"m2-{uuid.uuid4()}")
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=20)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Unit",
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=2,
        required_events_json=[],
    )
    session.add_all([project, episode, act, scene, beat])
    session.flush()
    split = build_dialogue_split_plan(
        _spec("One short sentence, then another short sentence."),
        effective_new_footage_sec=1.75,
        continuation_id="chain-b",
    )
    with pytest.raises(DialogueContinuationError, match="DIALOGUE_REPLAN_REQUIRED"):
        materialize_dialogue_continuation(
            session,
            project_id=project.id,
            episode_id=episode.id,
            beat_id=beat.id,
            dramatic_unit_id="unit-b",
            split_plan=split,
            accepted_clip_count=1,  # 1 accepted + 2 segments > max_clip_budget(2)
            beat_max_clip_budget=beat.max_clip_budget,
        )


def test_active_voice_binding_is_not_inferred_from_screen_position() -> None:
    first = ReferenceInjection(
        slot_kind=ReferenceSlotKind.AUDIO,
        slot_index=1,
        input_path="voice/a.wav",
        reference_id="ref-a",
        reference_version=2,
        checksum="a" * 64,
        subject_id="subject-a",
        entity_id="entity-a",
        speaker_key="speaker-a",
        is_primary_voice=True,
    )
    image = ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        input_path="picture/a.png",
        checksum="b" * 64,
    )
    spec = _spec()
    api_prompt = {"1": {"class_type": "LoadAudio", "inputs": {"audio": "voice/a.wav"}}}
    evidence = build_active_speech_bindings(spec, (first, image), api_prompt)
    assert evidence["valid"] is True
    assert evidence["active_speech_bindings"][0]["speaker_key"] == "speaker-a"
    assert evidence["active_speech_bindings"][0]["active_speech_audio_slot"] == 1


def test_speech_qc_distinguishes_truncation_and_silence() -> None:
    failed = speech_quality(expected_text="Hello there, friend.", observed_transcript="Hello", expected_sha256=None)
    silent = speech_quality(expected_text="", observed_transcript="hello world", silent=True)
    assert failed["status"] == "BLOCKING"
    assert silent["code"] == "UNEXPECTED_SPEECH_DETECTED"


def test_quality_report_never_converts_unavailable_to_pass() -> None:
    report = candidate_quality_report(
        candidate_id="candidate-a",
        components={"voice_identity": {"status": "NOT_EVALUATED"}},
    )
    assert report["overall_status"] == "NOT_EVALUATED"


def test_prompt_master_dialogue_bytes_have_one_authority() -> None:
    spec = _spec()
    result = PromptMaster().format_to_result(spec)
    assert result.dialogue_sha256 == dialogue_sha256(spec.dialogue_turns[0].text)
    assert spec.dialogue_turns[0].text in result.final_prompt


def test_temporal_drift_stays_not_evaluated_without_local_cv(tmp_path: Path) -> None:
    result = temporal_drift_quality(frames=[tmp_path / "missing.jpg"], transition_authorized=False)
    assert result["status"] == "NOT_EVALUATED"
