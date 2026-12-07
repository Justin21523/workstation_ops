"""LF2-R4T-F12 -- present_subject_keys LLM proposal wiring regression tests."""

from __future__ import annotations

import pytest

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.schemas import LLMClipProposal, LLMDialogueTurn, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding


def _bindings() -> tuple[SpeakerBinding, SpeakerBinding]:
    return (
        SpeakerBinding(speaker_key="luca", subject_index=1, character_label="Luca", audio_slot_index=1),
        SpeakerBinding(speaker_key="alberto", subject_index=2, character_label="Alberto", audio_slot_index=2),
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode A",
        act_title="Act A",
        scene_title="Harbor Scene",
        beat_title="Beat A",
        current_act={"id": "act-a"},
        current_scene={"id": "scene-a"},
        current_beat={
            "id": "beat-a",
            "required_events": [],
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
        },
        goal="Advance the beat",
        conflict="Hesitation",
        required_change="Move forward",
        current_temporal_authority={"time_of_day": "late golden hour", "lighting_phase": "golden hour"},
        valid_speakers=("luca", "alberto"),
        clip_planning_envelope={"temporal_transition_authorized": False},
        beat_execution_plan={
            "accepted_clip_count": 0, "min_clip_budget": 3, "target_clip_budget": 4,
            "max_clip_budget": 5, "required_events_remaining": [],
        },
    )


def _proposal(**overrides: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "advance",
        "story_intent": "They continue.",
        "style": "cinematic",
        "continuity": "continue",
        "camera": "medium",
        "actions": "characters act",
        "audio": "harbor ambience",
        "ending_state": "scene continues",
    }
    values.update(overrides)
    return LLMClipProposal.model_validate(values)


def test_explicit_narrow_presence_luca_alone() -> None:
    proposal = _proposal(present_subject_keys=("luca",))
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert spec.present_subject_keys == ("luca",)
    assert spec.field_provenance["present_subject_keys"] == "LLM_PROPOSAL"


def test_infers_presence_from_single_speaker_dialogue() -> None:
    proposal = _proposal(
        dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="luca", text="I can go."),),
    )
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert spec.present_subject_keys == ("luca",)
    assert spec.field_provenance["present_subject_keys"] == "BACKEND_COMPILER"


def test_infers_presence_from_both_speaking_dialogue() -> None:
    proposal = _proposal(
        dialogue_turns=(
            LLMDialogueTurn(order=1, speaker_key="luca", text="Ready?"),
            LLMDialogueTurn(order=2, speaker_key="alberto", text="Ready."),
        ),
    )
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert set(spec.present_subject_keys) == {"luca", "alberto"}


def test_fully_silent_unset_defaults_to_full_roster() -> None:
    proposal = _proposal()
    spec = compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
    assert set(spec.present_subject_keys) == {"luca", "alberto"}
    assert spec.field_provenance["present_subject_keys"] == "BACKEND_COMPILER"


def test_unbound_present_subject_key_rejected() -> None:
    proposal = _proposal(present_subject_keys=("mystery_npc",))
    with pytest.raises(ValueError, match="PRESENT_SUBJECT_KEYS_UNRESOLVED"):
        compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())


def test_active_speaker_not_in_supplied_present_subject_keys_rejected() -> None:
    proposal = _proposal(
        present_subject_keys=("luca",),
        dialogue_turns=(LLMDialogueTurn(order=1, speaker_key="alberto", text="Wait."),),
    )
    with pytest.raises(ValueError, match="active speaker"):
        compile_llm_proposal(proposal, _packet(), authority_bindings=_bindings())
