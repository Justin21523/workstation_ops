"""LF2-R4T-F13: scheduled/proposed/confirmed event-ID separation.

Covers the architecture correction the user required over the original F13
draft: `progression_mode` and event-ID selection are backend
BeatExecutionSchedule authority wherever the schedule leaves no real choice
-- never something re-asked of the LLM. This is what structurally eliminates
STORY_ALIGNMENT_NO_PROGRESS for the common single-event-per-slot case.
"""

from __future__ import annotations

import pytest

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding


def _packet(*, beat_execution_plan: dict[str, object]) -> StoryPacket:
    return StoryPacket.model_validate(
        {
            "episode_title": "Episode A",
            "current_act": {"id": "act-a", "sequence_number": 1},
            "current_scene": {"id": "scene-a"},
            "current_beat": {
                "id": "beat-a",
                "sequence_number": 1,
                "required_events": [
                    {"event_id": "arrive", "title": "arrives at the harbor"},
                    {"event_id": "look", "title": "looks toward the village"},
                ],
            },
            "act_title": "Act A",
            "scene_title": "Scene A",
            "beat_title": "Arrival",
            "goal": "Arrive",
            "conflict": "Hesitation",
            "required_change": "Move forward",
            "valid_speakers": ("speaker-a",),
            "clip_planning_envelope": {"act_id": "act-a", "scene_id": "scene-a", "beat_id": "beat-a"},
            "beat_execution_plan": beat_execution_plan,
        }
    )


def _proposal(**updates: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "A hesitant arrival becomes a deliberate first step",
        "story_intent": "The character chooses to move despite uncertainty.",
        "style": "stylized 3D, late golden hour",
        "continuity": "one continuous moment at the harbor",
        "camera": "a steady medium shot",
        "actions": "The character looks toward the village and takes one measured step.",
        "audio": "harbor water and stone footsteps",
        "ending_state": "The character is moving toward the village.",
    }
    values.update(updates)
    return LLMClipProposal.model_validate(values)


def _bindings() -> tuple[SpeakerBinding, ...]:
    return (
        SpeakerBinding(
            speaker_key="speaker-a",
            subject_index=1,
            character_label="Character A",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
    )


def test_single_allowed_event_is_backend_filled_not_llm_authored() -> None:
    """The common case: the schedule allows exactly one event. The compiler
    fills it in directly -- an LLM proposal that declares nothing at all for
    beat_event_ids/proposed_realized_event_ids must still compile with the
    scheduled event correctly realized, matching the milestone's explicit
    fix for STORY_ALIGNMENT_NO_PROGRESS."""
    packet = _packet(
        beat_execution_plan={
            "allowed_event_ids_this_clip": ["arrive"],
            "current_progression_mode": "ADVANCE",
        }
    )
    executable = compile_llm_proposal(_proposal(), packet, authority_bindings=_bindings())
    assert executable.scheduled_event_ids == ("arrive",)
    assert executable.beat_event_ids == ("arrive",)
    assert executable.beat_events_advanced == ("arrives at the harbor",)
    assert executable.progression_mode == "ADVANCE"
    assert executable.field_provenance["scheduled_event_ids"] == "PACING_AUTHORITY"
    assert executable.field_provenance["progression_mode"] == "PACING_AUTHORITY"


def test_multiple_allowed_events_require_llm_choice_within_schedule() -> None:
    packet = _packet(
        beat_execution_plan={
            "allowed_event_ids_this_clip": ["arrive", "look"],
            "current_progression_mode": "ADVANCE",
        }
    )
    executable = compile_llm_proposal(
        _proposal(proposed_realized_event_ids=("look",)),
        packet,
        authority_bindings=_bindings(),
    )
    assert executable.scheduled_event_ids == ("look",)
    assert executable.field_provenance["scheduled_event_ids"] == "LLM_PROPOSAL"


def test_llm_choice_outside_the_allowed_schedule_is_rejected() -> None:
    packet = StoryPacket.model_validate(
        {
            "episode_title": "Episode A",
            "current_act": {"id": "act-a", "sequence_number": 1},
            "current_scene": {"id": "scene-a"},
            "current_beat": {
                "id": "beat-a",
                "sequence_number": 1,
                "required_events": [
                    {"event_id": "arrive", "title": "arrives at the harbor"},
                    {"event_id": "look", "title": "looks toward the village"},
                    {"event_id": "wave", "title": "waves at a passing boat"},
                ],
            },
            "act_title": "Act A",
            "scene_title": "Scene A",
            "beat_title": "Arrival",
            "goal": "Arrive",
            "conflict": "Hesitation",
            "required_change": "Move forward",
            "valid_speakers": ("speaker-a",),
            "clip_planning_envelope": {"act_id": "act-a", "scene_id": "scene-a", "beat_id": "beat-a"},
            "beat_execution_plan": {
                "allowed_event_ids_this_clip": ["arrive", "look"],
                "current_progression_mode": "ADVANCE",
            },
        }
    )
    with pytest.raises(ValueError, match="LLM_EVENT_OUTSIDE_CURRENT_SCHEDULE"):
        compile_llm_proposal(
            _proposal(proposed_realized_event_ids=("wave",)),
            packet,
            authority_bindings=_bindings(),
        )


def test_bridge_slot_has_no_scheduled_events() -> None:
    """A legal BRIDGE unit: the schedule allows zero events for this
    ordinal. The compiler must not require the LLM to invent one."""
    packet = _packet(
        beat_execution_plan={
            "allowed_event_ids_this_clip": [],
            "current_progression_mode": "BRIDGE",
        }
    )
    executable = compile_llm_proposal(
        _proposal(emotional_goal="quiet resolve settling in"),
        packet,
        authority_bindings=_bindings(),
    )
    assert executable.scheduled_event_ids == ()
    assert executable.beat_events_advanced == ()
    assert executable.progression_mode == "BRIDGE"


def test_no_schedule_computed_falls_back_to_legacy_llm_authored_ids() -> None:
    """Callers that never populate beat_execution_plan (older/lighter
    direct unit tests) must keep pre-F13 behavior: trust the LLM-declared
    beat_event_ids directly rather than assuming zero allowed events."""
    packet = _packet(beat_execution_plan={})
    executable = compile_llm_proposal(
        _proposal(beat_event_ids=("arrive",)),
        packet,
        authority_bindings=_bindings(),
    )
    assert executable.scheduled_event_ids == ("arrive",)
    assert executable.beat_events_advanced == ("arrives at the harbor",)
