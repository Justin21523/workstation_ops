"""LF2-R4T-F13: STORY_POSITION_AUTHORITY narrowed to real violations only.

Live-run finding: "Execute the beat event 'Alberto enters...'" in a
proposal's `purpose` field burned a full replan even though it claims no
Beat identity, number, or completion -- just harmless metalinguistic
wording echoed from operator creative_direction phrasing. A genuine
numbered claim ("Execute Beat 1", "this is Beat 3") must still be blocked
regardless of whether the number happens to match the real current Beat.
"""

from __future__ import annotations

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.quality_gate import validate_story_identity_labels
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding


def _packet() -> StoryPacket:
    return StoryPacket.model_validate(
        {
            "episode_title": "Episode A",
            "current_act": {"id": "act-a", "sequence_number": 1},
            "current_scene": {"id": "scene-a"},
            "current_beat": {"id": "beat-a", "sequence_number": 1, "required_events": []},
            "act_title": "Act A",
            "scene_title": "Scene A",
            "beat_title": "Arrival",
            "goal": "Arrive",
            "conflict": "Hesitation",
            "required_change": "Move forward",
            "valid_speakers": ("speaker-a",),
            "clip_planning_envelope": {"act_id": "act-a", "scene_id": "scene-a", "beat_id": "beat-a"},
        }
    )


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


def _proposal(*, purpose: str) -> LLMClipProposal:
    return LLMClipProposal.model_validate(
        {
            "purpose": purpose,
            "story_intent": "The character moves forward with resolve.",
            "style": "stylized 3D, late golden hour",
            "continuity": "one continuous moment at the harbor",
            "camera": "a steady medium shot",
            "actions": "The character walks toward the village.",
            "audio": "harbor water and stone footsteps",
            "ending_state": "The character is closer to the village.",
        }
    )


def test_harmless_execute_beat_wording_is_sanitized_not_replanned() -> None:
    packet = _packet()
    proposal = _proposal(
        purpose="Execute the beat event 'Character A shows resolve' by walking forward with confidence."
    )
    compiled = compile_llm_proposal(proposal, packet, authority_bindings=_bindings())
    assert "execute" not in compiled.purpose.casefold()
    assert "beat" not in compiled.purpose.casefold()
    assert validate_story_identity_labels(compiled, packet) == []


def test_numbered_beat_claim_still_hard_blocked_even_when_matching() -> None:
    packet = _packet()
    proposal = _proposal(purpose="Execute Beat 1 before moving to the next Beat.")
    compiled = compile_llm_proposal(proposal, packet, authority_bindings=_bindings())
    errors = validate_story_identity_labels(compiled, packet)
    assert errors and "STORY_POSITION_AUTHORITY_MISMATCH" in errors[0]


def test_ordinary_prose_mentioning_beaten_or_advance_is_untouched() -> None:
    packet = _packet()
    proposal = _proposal(
        purpose="Character A advances confidently down the sun-beaten path toward home."
    )
    compiled = compile_llm_proposal(proposal, packet, authority_bindings=_bindings())
    assert compiled.purpose == proposal.purpose
    assert validate_story_identity_labels(compiled, packet) == []
