from __future__ import annotations

from types import SimpleNamespace

import pytest

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.quality_gate import validate_clip_quality, validate_silent_audio_contract
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.review_evidence import ReviewEvidence
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import (
    DialogueBoundaryHint,
    build_dialogue_split_plan,
    build_dialogue_timing_budget,
    segment_as_dialogue_turn,
    split_dialogue_turns,
)
from h3_studio.story.pacing_authority import beat_completion_allowed, build_beat_execution_plan
from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator


def _beat() -> SimpleNamespace:
    return SimpleNamespace(
        id="beat-a",
        min_clip_budget=3,
        target_clip_budget=4,
        max_clip_budget=5,
        required_events_json=[
            {"event_id": "event-a", "title": "arrives"},
            {"event_id": "event-b", "title": "greets"},
            {"event_id": "event-c", "title": "moves on"},
            {"event_id": "event-d", "title": "shares a plan"},
        ],
    )


def test_all_proposed_events_cannot_complete_before_hard_minimum() -> None:
    plan = build_beat_execution_plan(
        _beat(),
        accepted_clip_count=1,
        actual_events=(),
        actual_exit_condition_met=False,
    )
    assert plan.status == "UNDER_MIN"
    assert not beat_completion_allowed(plan)
    assert plan.allowed_event_ids_this_clip == ("event-b",)


def test_schedule_reserves_later_events() -> None:
    plan = build_beat_execution_plan(_beat(), accepted_clip_count=0, actual_events=())
    assert plan.allowed_event_ids_this_clip == ("event-a",)
    assert "event-b" in plan.reserved_event_ids_for_future_clips
    assert plan.current_scheduled_unit is not None
    assert plan.current_scheduled_unit["dramatic_role"] == "ESTABLISH"


def test_clip5_dialogue_is_rejected_before_render() -> None:
    line = (
        "And then Marco showed us this constellation map that's totally different from the old ones, "
        "and we had to use this new telescope at the observatory, it was so cool, I couldn't stop talking "
        "about it all week, did I tell you about the—"
    )
    spec = ClipSpec(
        purpose="share one school discovery",
        story_intent="Luca talks too quickly from excitement",
        style="warm stylized animation",
        continuity="continuous two shot",
        camera="static medium two shot",
        actions="Luca gestures while speaking.",
        audio="quiet harbor ambience",
        ending_state="Luca keeps talking.",
        bindings=(SpeakerBinding(speaker_key="speaker-a", subject_index=1, character_label="Character A", audio_slot_index=1, picture_slot_indexes=(1,)),),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="speaker-a", text=line),),
        first_speaker="speaker-a",
        last_speaker="speaker-a",
    )
    budget = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert len(line.split()) == 44
    assert budget.status == "BLOCK"
    report = validate_clip_quality(spec, effective_new_footage_sec=4.25)
    assert any("DIALOGUE_DURATION_OVER_BUDGET" in issue for issue in report.stages["TIMING_DENSITY"].issues)


def test_over_budget_dialogue_has_explicit_exact_continuation_segments() -> None:
    line = "First we mapped Orion, then we checked the comet chart, and then we ran outside to see the whole sky together."
    spec = ClipSpec(
        purpose="share one discovery",
        story_intent="an excited explanation",
        style="warm stylized animation",
        continuity="continuous two shot",
        camera="static medium two shot",
        actions="The speaker gestures while speaking.",
        audio="quiet harbor ambience",
        ending_state="The speaker continues the explanation.",
        bindings=(
            SpeakerBinding(
                speaker_key="character-a",
                subject_index=1,
                character_label="Character A",
                audio_slot_index=1,
                picture_slot_indexes=(1,),
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="character-a", text=line),),
        first_speaker="character-a",
        last_speaker="character-a",
    )
    budget = build_dialogue_timing_budget(spec, effective_new_footage_sec=2.0)
    segments = split_dialogue_turns(
        spec,
        effective_new_footage_sec=2.0,
        continuation_id="dialogue-chain-1",
    )

    assert budget.split_required is True
    assert budget.suggested_segment_count == len(segments)
    assert len(segments) > 1
    assert all(item.continuation_id == "dialogue-chain-1" for item in segments)
    assert [item.segment_index for item in segments] == list(range(1, len(segments) + 1))
    assert segments[-1].is_final is True
    assert all(not item.is_final for item in segments[:-1])
    assert " ".join(item.text for item in segments).split() == line.split()
    assert all(segment_as_dialogue_turn(item)["text"] == item.text for item in segments)

    split_plan = build_dialogue_split_plan(
        spec,
        effective_new_footage_sec=2.0,
        continuation_id="dialogue-chain-1",
    )
    assert split_plan.segment_count == len(segments)
    assert split_plan.continuation_id == "dialogue-chain-1"
    assert split_plan.source_dialogue_sha256
    assert "previous approved canonical Clip" in split_plan.continuity_policy


def test_semantic_boundary_hint_is_validated_and_preferred() -> None:
    line = "We could leave now, before the tide turns, and reach the lighthouse by dusk."
    spec = ClipSpec(
        purpose="make a plan",
        story_intent="the speaker urges action",
        style="natural drama",
        continuity="same harbor",
        camera="medium shot",
        actions="The speaker points toward the lighthouse.",
        audio="quiet harbor ambience",
        ending_state="the plan is proposed",
        bindings=(
            SpeakerBinding(
                speaker_key="speaker-a",
                subject_index=1,
                character_label="Character A",
                audio_slot_index=1,
                picture_slot_indexes=(1,),
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="speaker-a",
                text=line,
                boundary_hint=DialogueBoundaryHint(
                    hint_type="SEMANTIC", after_text="We could leave now, before the tide turns,"
                ),
            ),
        ),
    )
    segments = split_dialogue_turns(spec, effective_new_footage_sec=4.25, continuation_id="hint")
    assert segments[0].text == "We could leave now, before the tide turns,"
    assert segments[-1].boundary_hint is not None
    assert segment_as_dialogue_turn(segments[-1])["boundary_hint"]["hint_type"] == "SEMANTIC"


def test_interruption_is_typed_and_never_completes_authored_text() -> None:
    spec = ClipSpec(
        purpose="interrupt a warning",
        story_intent="the second speaker cuts in",
        style="natural drama",
        continuity="same room",
        camera="two shot",
        actions="The listener raises a hand.",
        audio="quiet room tone",
        ending_state="the warning remains unfinished",
        bindings=(
            SpeakerBinding(
                speaker_key="speaker-a", subject_index=1, character_label="A", audio_slot_index=1,
                picture_slot_indexes=(1,),
            ),
            SpeakerBinding(
                speaker_key="speaker-b", subject_index=2, character_label="B", audio_slot_index=2,
                picture_slot_indexes=(2,),
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1, speaker_key="speaker-a", text="If you open that door, I—",
                utterance_state="INTERRUPTED",
            ),
            DialogueTurn(
                order=2, speaker_key="speaker-b", text="I know. Stay behind me.",
                interrupts_turn_order=1,
            ),
        ),
        first_speaker="speaker-a",
        last_speaker="speaker-b",
    )
    assert spec.dialogue_turns[0].utterance_state == "INTERRUPTED"
    result = project_h3_execution_prompt(spec)
    assert "do not invent its missing ending" in result.text
    assert "interrupts unfinished turn 1" in result.text
    assert "If you open that door, I—" in result.text


def test_invalid_boundary_hint_cannot_be_used_as_an_executable_index() -> None:
    spec = ClipSpec(
        purpose="speak",
        story_intent="the speaker explains",
        style="natural drama",
        continuity="same room",
        camera="medium shot",
        actions="The speaker gestures.",
        audio="room tone",
        ending_state="the explanation continues",
        bindings=(
            SpeakerBinding(
                speaker_key="speaker-a", subject_index=1, character_label="A", audio_slot_index=1,
                picture_slot_indexes=(1,),
            ),
        ),
        dialogue_turns=(
            DialogueTurn(
                order=1, speaker_key="speaker-a", text="One idea, another idea, final idea.",
                boundary_hint=DialogueBoundaryHint(hint_type="SEMANTIC", after_text="not authored"),
            ),
        ),
    )
    with pytest.raises(ValueError, match="DIALOGUE_BOUNDARY_HINT_UNRESOLVED"):
        split_dialogue_turns(spec, effective_new_footage_sec=1.0)


def test_silent_contract_has_explicit_failure_codes() -> None:
    spec = ClipSpec(
        purpose="hold on the harbor",
        story_intent="quiet observation",
        style="warm stylized animation",
        continuity="continuous shot",
        camera="static shot",
        actions="The character watches the water.",
        audio="harbor ambience",
        ending_state="The character remains still.",
        bindings=(SpeakerBinding(speaker_key="speaker-a", subject_index=1, character_label="Character A", audio_slot_index=1, picture_slot_indexes=(1,)),),
    )
    assert validate_silent_audio_contract(spec) == []


def test_runtime_allocator_derives_geometry_compatible_quota() -> None:
    beats = [
        SimpleNamespace(id=f"b-{index}", sequence_number=index, min_clip_budget=3, target_clip_budget=4, max_clip_budget=5, archived_at=None)
        for index in range(37)
    ]
    episode = SimpleNamespace(
        id="episode-a",
        target_runtime_sec=660,
        acts=[SimpleNamespace(id="act-a", sequence_number=1, scenes=[SimpleNamespace(id="scene-a", sequence_number=1, beats=beats)])],
        clips=[],
    )
    allocation = EpisodeRuntimeAllocator().allocate(
        episode,
        start_effective_duration_sec=5.166667,
        continuation_effective_duration_sec=4.25,
    )
    assert allocation["estimated_total_clip_count"] == 155
    assert abs(allocation["predicted_final_runtime_sec"] - 659.666667) < 0.000001


def test_review_evidence_requires_explicit_ending_semantics() -> None:
    evidence = ReviewEvidence(
        candidate_id="00000000-0000-0000-0000-000000000001",
        ending_confirmation="MATCHES_PLANNED",
    )
    assert evidence.can_approve is True
