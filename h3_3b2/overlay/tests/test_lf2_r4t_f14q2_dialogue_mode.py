"""LF2-R4T-F14-Q2 -- explicit, structurally-required dialogue_mode contract.

Covers: the required live-schema enum (never null), backward-compatible
legacy inference (only when the key is genuinely absent), strict cross-field
consistency, request-scoped speaker enums, and deterministic single-Clip Arc
demotion that is only ever applied when provably lossless. No LLM/HTTP/DB
involved.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.planning.execution_contract import (
    compile_llm_proposal,
    parse_and_compile_clip_proposal,
)
from h3_studio.planning.schema_builder import build_llm_clip_schema
from h3_studio.planning.schemas import ClipSpec, LLMClipProposal, StoryPacket
from h3_studio.planning.service import PlanningService
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.story.speech_authority import SpeechAuthorityViolation

_BASE = {
    "purpose": "p",
    "story_intent": "s",
    "style": "st",
    "continuity": "c",
    "camera": "cam",
    "actions": "a",
    "audio": "au",
    "ending_state": "e",
}


# ---------------------------------------------------------------------------
# Live schema: dialogue_mode is required and null-free.
# ---------------------------------------------------------------------------


def test_dialogue_mode_is_required_and_excludes_null_in_live_schema() -> None:
    schema = build_llm_clip_schema(())
    assert "dialogue_mode" in schema["required"]
    prop = schema["properties"]["dialogue_mode"]
    assert prop["type"] == "string"
    assert set(prop["enum"]) == {"NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC"}
    assert "anyOf" not in prop
    assert "null" not in prop.get("type", "")


# ---------------------------------------------------------------------------
# Backward compatibility: only a genuinely ABSENT key is legacy data.
# ---------------------------------------------------------------------------


def test_legacy_payload_missing_key_with_arc_infers_multi_turn_arc() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "One line."},
                    {"order": 2, "speaker_key": "s2", "text": "Another line."},
                ],
            },
        }
    )
    assert proposal.dialogue_mode == "MULTI_TURN_ARC"
    assert proposal.dialogue_mode_source == "LEGACY_INFERRED"


def test_legacy_payload_missing_key_with_turns_infers_ordinary_dialogue() -> None:
    proposal = LLMClipProposal.model_validate(
        {**_BASE, "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}]}
    )
    assert proposal.dialogue_mode == "ORDINARY_DIALOGUE"
    assert proposal.dialogue_mode_source == "LEGACY_INFERRED"


def test_legacy_payload_missing_key_with_neither_infers_no_dialogue() -> None:
    proposal = LLMClipProposal.model_validate(dict(_BASE))
    assert proposal.dialogue_mode == "NO_DIALOGUE"
    assert proposal.dialogue_mode_source == "LEGACY_INFERRED"


def test_explicit_null_dialogue_mode_is_rejected_not_treated_as_legacy() -> None:
    """A live model response that includes the key with an explicit null is
    NOT legacy data (no historical payload shape ever emitted this field) --
    it must fail validation, not be silently inferred."""
    with pytest.raises(ValidationError, match="DIALOGUE_MODE_REQUIRED"):
        LLMClipProposal.model_validate({**_BASE, "dialogue_mode": None})


# ---------------------------------------------------------------------------
# Strict cross-field consistency.
# ---------------------------------------------------------------------------


def test_no_dialogue_with_turns_rejected() -> None:
    with pytest.raises(ValidationError, match="DIALOGUE_MODE_INCONSISTENT"):
        LLMClipProposal.model_validate(
            {
                **_BASE,
                "dialogue_mode": "NO_DIALOGUE",
                "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}],
            }
        )


def test_ordinary_dialogue_with_empty_turns_rejected() -> None:
    with pytest.raises(ValidationError, match="DIALOGUE_MODE_INCONSISTENT"):
        LLMClipProposal.model_validate({**_BASE, "dialogue_mode": "ORDINARY_DIALOGUE"})


def test_ordinary_dialogue_with_stray_arc_proposal_is_repaired_not_rejected() -> None:
    """LF2-R4T-F14-Q2 holdout finding: a real live response often declares a
    non-ARC mode (dialogue_turns already fully carries the content) while
    still attaching a leftover dialogue_arc_proposal -- llama.cpp's schema
    has no way to conditionally forbid a property from another property's
    enum value. Dropping the stray proposal is lossless (ORDINARY_DIALOGUE's
    authority is dialogue_turns) so this is repaired, not hard-rejected."""
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "ORDINARY_DIALOGUE",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "One line."},
                    {"order": 2, "speaker_key": "s2", "text": "Another line."},
                ],
            },
        }
    )
    assert proposal.dialogue_mode == "ORDINARY_DIALOGUE"
    assert proposal.dialogue_arc_proposal is None
    assert proposal.dialogue_arc_proposal_dropped is True
    assert proposal.dialogue_turns[0].text == "One line."


def test_no_dialogue_with_stray_arc_proposal_is_repaired_not_rejected() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "NO_DIALOGUE",
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "One line."},
                    {"order": 2, "speaker_key": "s2", "text": "Another line."},
                ],
            },
        }
    )
    assert proposal.dialogue_mode == "NO_DIALOGUE"
    assert proposal.dialogue_arc_proposal is None
    assert proposal.dialogue_arc_proposal_dropped is True
    assert proposal.dialogue_turns == ()


def test_multi_turn_arc_keeps_its_arc_proposal_undropped() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "MULTI_TURN_ARC",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "One line."},
                    {"order": 2, "speaker_key": "s2", "text": "Another line."},
                ],
            },
        }
    )
    assert proposal.dialogue_arc_proposal is not None
    assert proposal.dialogue_arc_proposal_dropped is False


def test_multi_turn_arc_without_arc_proposal_rejected() -> None:
    with pytest.raises(ValidationError, match="DIALOGUE_MODE_INCONSISTENT"):
        LLMClipProposal.model_validate(
            {
                **_BASE,
                "dialogue_mode": "MULTI_TURN_ARC",
                "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}],
            }
        )


def test_multi_turn_arc_with_empty_dialogue_turns_rejected() -> None:
    """A MULTI_TURN_ARC Clip must still declare this Clip's own segment in
    dialogue_turns -- an empty array is not a documented/supported way to
    smuggle in a silent Arc segment."""
    with pytest.raises(ValidationError, match="DIALOGUE_MODE_INCONSISTENT"):
        LLMClipProposal.model_validate(
            {
                **_BASE,
                "dialogue_mode": "MULTI_TURN_ARC",
                "dialogue_arc_proposal": {
                    "participants": ["s1", "s2"],
                    "turns": [
                        {"order": 1, "speaker_key": "s1", "text": "One line."},
                        {"order": 2, "speaker_key": "s2", "text": "Another line."},
                    ],
                },
            }
        )


def test_valid_multi_turn_arc_round_trips() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "MULTI_TURN_ARC",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One line."}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "One line."},
                    {"order": 2, "speaker_key": "s2", "text": "Another line."},
                ],
            },
        }
    )
    assert proposal.dialogue_mode == "MULTI_TURN_ARC"
    assert proposal.dialogue_mode_source == "MODEL_EXPLICIT"


# ---------------------------------------------------------------------------
# Request-scoped speaker enum.
# ---------------------------------------------------------------------------


def test_speaker_key_enum_is_scoped_to_supplied_valid_speakers() -> None:
    schema = build_llm_clip_schema((), ("s1", "s2"))
    turn_speaker = schema["$defs"]["LLMDialogueTurn"]["properties"]["speaker_key"]
    arc_turn_speaker = schema["$defs"]["DialogueArcTurn"]["properties"]["speaker_key"]
    participants_items = schema["$defs"]["LLMDialogueArcProposal"]["properties"]["participants"]["items"]
    assert turn_speaker["enum"] == ["s1", "s2"]
    assert arc_turn_speaker["enum"] == ["s1", "s2"]
    assert participants_items["enum"] == ["s1", "s2"]


def test_speaker_key_enum_never_hardcodes_a_fixed_cast() -> None:
    schema = build_llm_clip_schema((), ("alpha", "beta", "gamma"))
    assert schema["$defs"]["LLMDialogueTurn"]["properties"]["speaker_key"]["enum"] == [
        "alpha",
        "beta",
        "gamma",
    ]


def test_empty_valid_speakers_leaves_speaker_key_unconstrained() -> None:
    schema = build_llm_clip_schema(())
    assert "enum" not in schema["$defs"]["LLMDialogueTurn"]["properties"]["speaker_key"]


def test_proposed_realized_event_ids_enum_still_scoped_alongside_dialogue_mode() -> None:
    schema = build_llm_clip_schema(("event-a", "event-b"), ("s1", "s2"))
    assert "dialogue_mode" in schema["required"]
    assert schema["properties"]["proposed_realized_event_ids"]["items"]["enum"] == [
        "event-a",
        "event-b",
    ]


# ---------------------------------------------------------------------------
# Single-Clip Arc demotion: only when provably lossless.
# ---------------------------------------------------------------------------


def _spec(dialogue_turns: tuple[DialogueTurn, ...]) -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="a confrontation begins",
        style="cinematic",
        continuity="continuous",
        camera="medium two-shot",
        actions="Characters face each other.",
        audio="quiet ambience",
        ending_state="mid-conversation",
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="A",
                subject_id="sa", entity_id="ea", audio_slot_index=1, picture_slot_indexes=(1,),
            ),
            SpeakerBinding(
                speaker_key="s2", subject_index=2, character_label="B",
                subject_id="sb", entity_id="eb", audio_slot_index=2, picture_slot_indexes=(2,),
            ),
        ),
        dialogue_turns=dialogue_turns,
        first_speaker=dialogue_turns[0].speaker_key,
        last_speaker=dialogue_turns[-1].speaker_key,
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Test Episode",
        act_title="Act A",
        scene_title="Scene A",
        beat_title="Beat A",
        goal="reach an understanding",
        conflict="mutual mistrust",
        required_change="trust partially restored",
        valid_speakers=("s1", "s2"),
    )


def test_single_clip_arc_is_demoted_when_dialogue_turns_matches_exactly() -> None:
    spec = _spec(
        (
            DialogueTurn(order=1, speaker_key="s1", text="Quick question."),
            DialogueTurn(order=2, speaker_key="s2", text="Quick answer."),
        )
    )
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["s1", "s2"],
            "turns": [
                {"order": 1, "speaker_key": "s1", "text": "Quick question."},
                {"order": 2, "speaker_key": "s2", "text": "Quick answer."},
            ],
        },
    )
    # A generous footage budget packs both short turns into one segment.
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=30.0)
    assert evidence == {"status": "ARC_DEMOTED_SINGLE_CLIP", "segment_count": 1}
    assert getattr(spec, "_dialogue_arc_plan", None) is None
    # Nothing was discarded: the Clip's own dialogue_turns are untouched.
    assert spec.dialogue_turns[0].text == "Quick question."


def test_single_clip_arc_demotion_rejected_when_not_lossless() -> None:
    """dialogue_turns diverges from the arc's own single-segment content
    (here: a third arc turn spec.dialogue_turns never carried) -- this must
    never be silently treated as an equivalent demotion."""
    spec = _spec((DialogueTurn(order=1, speaker_key="s1", text="Quick question."),))
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["s1", "s2"],
            "turns": [
                {"order": 1, "speaker_key": "s1", "text": "Quick question."},
                {"order": 2, "speaker_key": "s2", "text": "Quick answer."},
            ],
        },
    )
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=30.0)
    assert evidence == {"status": "ARC_SINGLE_CLIP_DEMOTION_NOT_LOSSLESS", "segment_count": 1}
    assert getattr(spec, "_dialogue_arc_plan", None) is None


def test_single_speaker_arc_rejected_as_not_a_genuine_exchange() -> None:
    spec = _spec((DialogueTurn(order=1, speaker_key="s1", text="One line."),))
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["s1"],
            "turns": [
                {"order": 1, "speaker_key": "s1", "text": "One line."},
                {"order": 2, "speaker_key": "s1", "text": "Another different line."},
            ],
        },
    )
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=30.0)
    assert evidence == {"status": "DISCARDED", "reason": "DIALOGUE_ARC_SINGLE_SPEAKER_NOT_EXCHANGE"}


# ---------------------------------------------------------------------------
# D1 stays backend timing authority: a long single-speaker ORDINARY_DIALOGUE
# line compiles with its exact text intact and never needs dialogue_mode to
# survive into the compiled execution contract.
# ---------------------------------------------------------------------------


def test_long_single_speaker_ordinary_dialogue_preserves_exact_text_for_d1() -> None:
    long_line = (
        "This is a long single speaker monologue line that keeps going, well "
        "past what one Clip can hold, so backend D1 timing authority -- never "
        "the model -- decides if it must split across Clips."
    )
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "ORDINARY_DIALOGUE",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": long_line}],
        }
    )
    packet = StoryPacket(
        episode_title="t", act_title="a", scene_title="s", beat_title="b",
        goal="g", conflict="c", required_change="r", valid_speakers=("s1", "s2"),
    )
    spec = compile_llm_proposal(proposal, packet)
    assert spec.dialogue_turns[0].text == long_line
    assert "dialogue_mode" not in spec.model_dump()
    assert getattr(spec, "_dialogue_mode", None) == "ORDINARY_DIALOGUE"
    assert getattr(spec, "_dialogue_mode_source", None) == "MODEL_EXPLICIT"


# ---------------------------------------------------------------------------
# LF2-R4T-F15-G: final executable-boundary SpeechRequirement enforcement.
# No compiled ClipSpec may contradict the Beat's resolved authority, on
# either the normal compile_llm_proposal path or the legacy adapter path.
# ---------------------------------------------------------------------------


def _packet_with_requirement(requirement: str) -> StoryPacket:
    return StoryPacket(
        episode_title="t", act_title="a", scene_title="s", beat_title="b",
        goal="g", conflict="c", required_change="r", valid_speakers=("s1", "s2"),
        speech_requirement={
            "speech_requirement": requirement,
            "source": "STORY_AUTHORING",
            "version": 1,
        },
    )


def test_required_speech_cannot_compile_to_no_dialogue() -> None:
    proposal = LLMClipProposal.model_validate(
        {**_BASE, "dialogue_mode": "NO_DIALOGUE"}
    )
    packet = _packet_with_requirement("REQUIRED")
    with pytest.raises(SpeechAuthorityViolation, match="SPEECH_REQUIREMENT_REQUIRED_NO_DIALOGUE"):
        compile_llm_proposal(proposal, packet)


def test_forbidden_speech_cannot_compile_dialogue() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "ORDINARY_DIALOGUE",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Hello there."}],
        }
    )
    packet = _packet_with_requirement("FORBIDDEN")
    with pytest.raises(SpeechAuthorityViolation, match="SPEECH_REQUIREMENT_FORBIDS_DIALOGUE"):
        compile_llm_proposal(proposal, packet)


def test_required_speech_compiles_normally_with_real_dialogue() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            **_BASE,
            "dialogue_mode": "ORDINARY_DIALOGUE",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Hello there."}],
        }
    )
    packet = _packet_with_requirement("REQUIRED")
    spec = compile_llm_proposal(proposal, packet)
    assert spec.dialogue_turns[0].text == "Hello there."


def test_legacy_adapter_path_also_enforces_speech_requirement() -> None:
    """parse_and_compile_clip_proposal's "bindings in payload" branch
    bypasses compile_llm_proposal entirely -- it needs its own assertion."""
    legacy_payload = {
        **_BASE,
        "bindings": [
            {
                "speaker_key": "sa", "subject_index": 1, "character_label": "A",
                "subject_id": "sa", "entity_id": "ea", "audio_slot_index": 1,
                "picture_slot_indexes": (1,),
            },
        ],
        "present_subject_keys": ["sa"],
    }
    packet = _packet_with_requirement("REQUIRED")
    with pytest.raises(SpeechAuthorityViolation, match="SPEECH_REQUIREMENT_REQUIRED_NO_DIALOGUE"):
        parse_and_compile_clip_proposal(legacy_payload, packet)


def test_genuine_multi_clip_arc_still_materializes() -> None:
    spec = _spec((DialogueTurn(order=1, speaker_key="s1", text="Why did you not tell me?"),))
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["s1", "s2"],
            "turns": [
                {"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"},
                {"order": 2, "speaker_key": "s2", "text": "I was afraid you would blame yourself."},
            ],
        },
    )
    evidence = PlanningService._attach_dialogue_arc_plan_if_valid(spec, _packet(), effective_footage=4.25)
    assert evidence is not None
    assert evidence["status"] == "ACCEPTED"
    assert getattr(spec, "_dialogue_arc_plan", None) is not None
