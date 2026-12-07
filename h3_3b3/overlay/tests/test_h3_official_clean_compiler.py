"""H3 Production Studio -- official-clean compiler hardening.

Covers the plan's binding requirements: the six-section MiniMax H3 Ref2VA
envelope is UNCHANGED (H3_OFFICIAL_CLEAN_REF2VA_V1 is a content profile,
not a different grammar); the N-turn-generic dialogue-block-count
invariant (AUTHORIZED_DIALOGUE_TURN_COUNT == DIALOGUE_BLOCK_COUNT, not
"one <d> total"); the structural CharacterTargetParticipation authority
(current-speaker role resolved from typed dialogue-turn data, not regex);
the structural continuation-boundary authority for CONTINUE speaker
switches; Subject/Picture numbering staying independent from Sx/Audio
numbering; expressive (not motionless) silent listeners; no backend
metadata leak; single resolved camera authority.
"""

from __future__ import annotations

import re

import pytest

from h3_studio.planning.h3_execution_prompt import (
    H3_OFFICIAL_CLEAN_REF2VA_V1,
    ContinuationEndingStateConflict,
    H3PromptCompilationError,
    project_h3_execution_prompt,
    resolve_continuation_boundary,
    resolve_target_participation,
    validate_dialogue_occurrences,
)
from h3_studio.planning.schemas import ClipSpec, DialogueTurn, SpeakerBinding


def _bindings() -> tuple[SpeakerBinding, SpeakerBinding]:
    return (
        SpeakerBinding(
            speaker_key="s1", subject_index=1, character_label="luca",
            picture_slot_indexes=(1,), audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="s2", subject_index=2, character_label="alberto",
            picture_slot_indexes=(2,), audio_slot_index=2,
        ),
    )


def _spec(*, dialogue_turns: tuple[DialogueTurn, ...] = (), actions: str = "Both stand quietly at the rail.") -> ClipSpec:
    b1, b2 = _bindings()
    return ClipSpec(
        purpose="scene",
        story_intent="Two friends share a moment.",
        style="warm, cinematic",
        continuity="Same harbor location.",
        camera="Medium two-shot",
        actions=actions,
        audio="harbor ambience",
        ending_state="Both remain still.",
        bindings=(b1, b2),
        present_subject_keys=("s1", "s2"),
        dialogue_turns=dialogue_turns,
    )


def test_zero_turns_produces_zero_dialogue_blocks() -> None:
    spec = _spec(dialogue_turns=())
    result = project_h3_execution_prompt(spec, speech_requirement="FORBIDDEN")
    assert len(re.findall(r"<d>.*?</d>", result.text, re.S)) == 0
    assert result.mode == "SILENT"


def test_one_turn_produces_exactly_one_block() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="It was huge!", language="English"),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"s1": "<Audio 1>"}, speech_requirement="REQUIRED")
    assert len(re.findall(r"<d>.*?</d>", result.text, re.S)) == 1
    occurrences = validate_dialogue_occurrences(result.text, spec)
    assert sum(occurrences.values()) == 1


def test_a_to_b_produces_exactly_two_blocks_correct_order() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="s1", text="Marco showed me the harbor.", language="English"),
        DialogueTurn(order=2, speaker_key="s2", text="That sounds incredible.", language="English"),
    ))
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"s1": "<Audio 1>", "s2": "<Audio 2>"}, speech_requirement="REQUIRED",
    )
    assert len(re.findall(r"<d>.*?</d>", result.text, re.S)) == 2
    first = result.text.index("Marco showed me the harbor.")
    second = result.text.index("That sounds incredible.")
    assert first < second


def test_a_to_b_to_a_produces_exactly_three_blocks_token_reused() -> None:
    spec = _spec(dialogue_turns=(
        DialogueTurn(order=1, speaker_key="s1", text="Why did you not tell me?", language="English"),
        DialogueTurn(order=2, speaker_key="s2", text="I was afraid.", language="English"),
        DialogueTurn(order=3, speaker_key="s1", text="I understand now.", language="English"),
    ))
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"s1": "<Audio 1>", "s2": "<Audio 2>"}, speech_requirement="REQUIRED",
    )
    assert len(re.findall(r"<d>.*?</d>", result.text, re.S)) == 3
    # s1's returning turn reuses (S1) -- no (S3) is ever minted for the
    # returning speaker within the same target. The timeline (inside
    # detailed_description) is where each dialogue occurrence lives;
    # subject_definitions carries one additional identity-declaration
    # occurrence of (S1), which is a separate, legitimate mention.
    assert "(S3)" not in result.text
    timeline = result.sections["detailed_description"]
    assert timeline.count("(S1)") == 2  # s1's two dialogue turns
    assert timeline.count("(S2)") == 1  # s2's one dialogue turn


def test_dialogue_block_count_mismatch_raises_on_stray_extra_block() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="It was huge!", language="English"),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"s1": "<Audio 1>"}, speech_requirement="REQUIRED")
    # Simulate a duplicated trailing dialogue block (the real Q2-C2 defect).
    tampered = result.text + "\n\nDialogue execution:\n<d>[English] It was huge!</d>"
    with pytest.raises(H3PromptCompilationError, match=r"DIALOGUE_BLOCK_COUNT_MISMATCH|DIALOGUE_DUPLICATED"):
        validate_dialogue_occurrences(tampered, spec)


def test_official_six_section_structure_unchanged() -> None:
    """H3_OFFICIAL_CLEAN_REF2VA_V1 is a content profile, never a different
    grammar -- all six official labels must remain, in order."""
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="It was huge!", language="English"),))
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"s1": "<Audio 1>"}, speech_requirement="REQUIRED")
    labels = ["subject_definitions", "summary", "retention_analysis", "detailed_description", "overall_soundscape", "non_diegetic_music"]
    assert list(result.sections.keys()) == labels
    positions = [result.text.index(f"{label}:") for label in labels]
    assert positions == sorted(positions)
    assert H3_OFFICIAL_CLEAN_REF2VA_V1 == "h3-official-clean-ref2va-v1"


def test_subject_picture_numbering_independent_of_audio_sx_numbering() -> None:
    """Alberto is visual Subject 2/Picture 2 but becomes local (S1)/Audio 1
    when he is the first (only) active speaker in this target -- both
    numbering domains resolve to the SAME Character."""
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s2", text="A giant cat?", language="English"),))
    plan = resolve_target_participation(spec, speaker_audio_tags={"s2": "<Audio 1>"})
    alberto = next(p for p in plan.participations if p.character_label == "alberto")
    assert alberto.subject_index == 2  # visual numbering unaffected
    assert alberto.target_local_speaker_token == "(S1)"  # vocal numbering independent
    assert alberto.role == "ACTIVE_SPEAKER"
    assert alberto.is_active_speaker is True
    luca = next(p for p in plan.participations if p.character_label == "luca")
    assert luca.role == "SILENT_LISTENER"
    assert luca.is_active_speaker is False
    assert luca.audio_slot_index is None


def test_non_diegetic_music_defaults_to_na_when_no_intent() -> None:
    spec = _spec(dialogue_turns=())
    result = project_h3_execution_prompt(spec, speech_requirement="FORBIDDEN")
    assert "non_diegetic_music:\nN/A" in result.text


def test_non_diegetic_music_reflects_real_authorized_music_intent() -> None:
    spec = _spec(dialogue_turns=())
    spec = spec.model_copy(update={"music_intent": "gentle instrumental strings"})
    result = project_h3_execution_prompt(spec, speech_requirement="FORBIDDEN")
    assert "non_diegetic_music:\ngentle instrumental strings" in result.text


def test_non_diegetic_music_never_carries_vocal_music_semantics() -> None:
    spec = _spec(dialogue_turns=())
    spec = spec.model_copy(update={"music_intent": "soft choir singing lyrics"})
    result = project_h3_execution_prompt(spec, speech_requirement="FORBIDDEN")
    # Vocal/lyrical music intent is never authorized for NO_DIALOGUE -- falls
    # back to N/A rather than leaking sung/spoken content into the H3 prompt.
    assert "non_diegetic_music:\nN/A" in result.text
    assert "choir" not in result.text
    assert "singing" not in result.text


def test_overall_soundscape_reflects_ambience_intent_with_no_speech_semantics() -> None:
    spec = _spec(dialogue_turns=(), actions="Both stand quietly at the rail.")
    result = project_h3_execution_prompt(spec, speech_requirement="FORBIDDEN")
    soundscape = result.sections["overall_soundscape"]
    assert "harbor ambience" in soundscape
    for forbidden in ("voices", "conversation", "narration", "speech"):
        assert forbidden not in soundscape.lower()


def test_participation_speech_leak_blocked_structurally() -> None:
    """A Character the typed participation authority resolved as
    SILENT_LISTENER must never receive positive speech behavior in the
    resolved story_action -- this is checked structurally against the
    resolved participation plan, not merely by scanning for verbs."""
    from h3_studio.planning.h3_execution_prompt import _reject_participation_speech_leak

    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="It was huge!", language="English"),))
    plan = resolve_target_participation(spec, speaker_audio_tags={"s1": "<Audio 1>"})
    with pytest.raises(H3PromptCompilationError, match="TARGET_PARTICIPATION_SPEECH_LEAK"):
        _reject_participation_speech_leak(plan, "Alberto speaks with excitement about the trip.")
    # A silent listener's rich physical action is never blocked.
    _reject_participation_speech_leak(plan, "Alberto crosses his arms and looks away in disbelief.")


def test_expressive_silent_listener_physical_prose_survives_sanitization() -> None:
    from h3_studio.planning.execution_contract import _enforce_speaker_action_consistency

    payload = {
        "actions": "Alberto crosses his arms, turns toward the water, and shifts his posture uneasily.",
        "purpose": "Alberto listens.",
        "story_intent": "Luca explains.",
        "continuity": "Alberto walks a few steps and touches the rail.",
        "ending_state": "Alberto looks away with a closed-mouth smile.",
    }
    original_actions = payload["actions"]
    _enforce_speaker_action_consistency(payload, silent_character_labels=["alberto"])
    assert payload["actions"] == original_actions  # no speech verbs, nothing rewritten
    assert "crosses his arms" in payload["actions"]
    assert "touches the rail" in payload["continuity"]
    assert "closed-mouth smile" in payload["ending_state"]


def test_continuation_boundary_resolves_speaker_switch() -> None:
    previous_ending = {
        "description": "Alberto just finished his line.",
        "speaker_boundary": {
            "last_speaker": "alberto",
            "all_mouths_closed_at_boundary": True,
            "active_speaker_at_boundary": None,
        },
    }
    boundary = resolve_continuation_boundary(
        previous_approved_ending=previous_ending,
        current_active_speaker_key="s1",
        current_active_speaker_label="luca",
    )
    assert boundary["previous_last_speaker"] == "alberto"
    assert boundary["current_first_speaker"] == "luca"
    assert boundary["previous_speaker_closed"] is True
    assert boundary["silent_boundary"] == "RESOLVED"
    assert boundary["current_speaker_activation"] == "PASS"
    assert boundary["boundary_switch"] is True


def test_continuation_boundary_conflict_fails_closed() -> None:
    previous_ending = {
        "speaker_boundary": {
            "last_speaker": "alberto",
            "all_mouths_closed_at_boundary": True,
            "active_speaker_at_boundary": "alberto",
        },
    }
    with pytest.raises(ContinuationEndingStateConflict, match="CONTINUATION_ENDING_STATE_CONFLICT"):
        resolve_continuation_boundary(
            previous_approved_ending=previous_ending,
            current_active_speaker_key="s1",
            current_active_speaker_label="luca",
        )


def test_continue_speaker_switch_end_to_end_prompt_reflects_boundary() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="It was huge!", language="English"),))
    previous_ending = {
        "description": "Alberto just finished asking his question.",
        "speaker_boundary": {
            "last_speaker": "alberto",
            "all_mouths_closed_at_boundary": True,
            "active_speaker_at_boundary": None,
        },
    }
    result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags={"s1": "<Audio 1>"},
        previous_approved_ending=previous_ending,
        workflow_role="CONTINUE",
        speech_requirement="REQUIRED",
    )
    detailed = result.sections["detailed_description"]
    assert "mouth" in detailed.casefold() and "closed" in detailed.casefold()
    assert "<Subject 1> (S1) <Audio 1> says: <d>[English] It was huge!</d>" in detailed


def test_no_backend_metadata_leak_in_any_section() -> None:
    spec = _spec(dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="It was huge!", language="English"),))
    previous_ending = {
        "description": "Scene continues.",
        "evidence": {"source_candidate_id": "cand-123", "rendered_video_sha256": "a" * 64},
        "confirmation_mode": "HUMAN_CONFIRMED",
    }
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"s1": "<Audio 1>"},
        environment_authority={"scene_continuity_mode": "SAME_SCENE", "source": "SCENE_BEAT_AUTHORITY"},
        previous_approved_ending=previous_ending,
        speech_requirement="REQUIRED",
    )
    assert "cand-123" not in result.text
    assert "a" * 64 not in result.text
    assert "SCENE_BEAT_AUTHORITY" not in result.text
    assert "confirmation_mode" not in result.text


def test_camera_authority_singular_no_static_and_movement_conflict() -> None:
    from h3_studio.planning.h3_execution_prompt import (
        ResolvedExecutionIntent,
        validate_resolved_execution_intent,
    )

    spec = _spec(dialogue_turns=())
    contradictory = ResolvedExecutionIntent(
        story_action="A calm scene.",
        camera="The camera holds a static shot while it also pushes in on the subjects.",
        audio_policy="ambience",
        mode="SILENT",
    )
    errors = validate_resolved_execution_intent(contradictory, spec, speech_requirement="FORBIDDEN")
    assert "RESOLVED_INTENT_STATIC_AND_MOVING_CAMERA_SAME_SHOT" in errors
