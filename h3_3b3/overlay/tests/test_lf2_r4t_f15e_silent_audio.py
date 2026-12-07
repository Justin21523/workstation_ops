from __future__ import annotations

import pytest
from test_lf2_r4t_prompt_closure_r2 import _silent_spec

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.h3_execution_prompt import (
    H3PromptCompilationError,
    project_h3_execution_prompt,
    project_silent_direction,
)
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding
from h3_studio.production.speech_contract import (
    project_silent_audio,
    validate_silent_text_audio,
)


@pytest.mark.parametrize(
    "audio",
    [
        "Luca's voice is clear and energetic, slightly faster than normal conversation pace.",
        "The conversation continues under the harbor ambience.",
        "A character speaks softly while the camera holds.",
        "The human speech is distant but intelligible.",
    ],
)
def test_no_dialogue_rejects_unowned_speech_language(audio: str) -> None:
    spec = _silent_spec(actions="The subjects hold a quiet reaction.", audio=audio)

    errors = validate_silent_text_audio(spec)
    assert errors and errors[0].startswith("SILENT_CONTRACT_SPOKEN_AUDIO_LEAK:")
    with pytest.raises(H3PromptCompilationError, match="SILENT_EXECUTION_PROMPT_SPEECH_LEAK"):
        project_h3_execution_prompt(spec)


@pytest.mark.parametrize(
    "audio",
    [
        "Distant harbor water lapping against stone steps; a sea breeze through dry grass.",
        "A low market murmur and footsteps on uneven pavement.",
        "The wind hums through the rigging while waves strike the pier.",
    ],
)
def test_environmental_soundscape_remains_valid(audio: str) -> None:
    spec = _silent_spec(actions="The subjects hold a quiet reaction.", audio=audio)

    assert validate_silent_text_audio(spec) == []
    result = project_h3_execution_prompt(spec)
    assert result.mode == "SILENT"
    assert audio in result.sections["overall_soundscape"]


def test_named_murmur_is_not_treated_as_ambient_sound() -> None:
    spec = _silent_spec(
        actions="Luca watches the harbor.",
        audio="Luca murmurs while Alberto watches the harbor.",
    )

    assert validate_silent_text_audio(spec)


def test_silent_projection_removes_inherited_spoken_clause() -> None:
    projected = project_silent_audio(
        "Quiet harbor water. A gentle breeze. Quiet harbor ambience under dialogue."
    )
    assert projected == "Quiet harbor water. A gentle breeze."
    assert "dialogue" not in projected.casefold()


def test_real_qwen_silent_proposal_is_projected_before_final_prompt() -> None:
    """The live failure shape must not reach quality validation or H3."""

    proposal = LLMClipProposal.model_validate(
        {
            "purpose": "Luca continues across the harbor path.",
            "story_intent": "Hold the quiet visual beat.",
            "style": "Natural coastal light.",
            "continuity": "Luca is mid-sentence with his mouth open as the prior clip continues.",
            "camera": "Follow Luca as he speaks excitedly.",
            "actions": "Luca keeps walking and gesturing as he speaks excitedly about school.",
            "audio": "Distant harbor sounds, footsteps on stone, light sea breeze. Luca's voice is clear and energetic.",
            "ending_state": "Luca finishes mid-sentence with his mouth open.",
            "dialogue_mode": "NO_DIALOGUE",
        }
    )
    packet = StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="Goal",
        conflict="Conflict",
        required_change="Change",
        valid_speakers=("s1",),
        production_constraints={
            "speaker_bindings": [
                SpeakerBinding(
                    speaker_key="s1",
                    subject_index=1,
                    character_label="Luca",
                    audio_slot_index=1,
                ).model_dump(mode="json")
            ]
        },
    )

    spec = compile_llm_proposal(proposal, packet)
    result = project_h3_execution_prompt(spec)

    assert result.mode == "SILENT"
    assert "voice is clear" not in result.text.casefold()
    assert "speaks excitedly" not in result.text.casefold()
    assert "mid-sentence" not in result.text.casefold()
    assert "mouth open" not in result.text.casefold()
    assert getattr(spec, "_silent_proposal_projection", {})


def test_silent_direction_projection_preserves_physical_prefix() -> None:
    projected, changed = project_silent_direction(
        "Luca keeps walking and gesturing as he speaks excitedly about school."
    )
    assert changed is True
    assert "keeps walking" in projected
    assert "speaks" not in projected.casefold()


def test_real_qwen_silent_director_projection_preserves_camera_and_blocking() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            "purpose": "Hold a quiet harbor reaction.",
            "story_intent": "Show the characters listening without dialogue.",
            "style": "Natural coastal light.",
            "continuity": "Continue the approved harbor position.",
            "camera": "a stable medium two-shot",
            "actions": "Luca watches the water while Alberto turns toward him.",
            "audio": "Harbor water and a light sea breeze.",
            "ending_state": "Both subjects remain still with closed mouths.",
            "dialogue_mode": "NO_DIALOGUE",
            "scene_director_plan": {
                "visual_objective": "Hold the quiet reaction.",
                "coverage_strategy": "Keep both listeners readable while Luca speaks.",
                "camera_style": "A restrained observational camera.",
                "transition_language": "Preserve the continuous scene.",
            },
            "shot_intent": {
                "shot_purpose": "REACTION_EMPHASIS",
                "start_framing": "a medium two-shot",
                "end_framing": "a medium two-shot",
            },
            "spatial_blocking": [
                {
                    "subject_index": 1,
                    "horizontal_zone": "LEFT",
                    "depth_zone": "MIDGROUND",
                    "motion_action": "Speaks with genuine excitement.",
                },
                {
                    "subject_index": 2,
                    "horizontal_zone": "RIGHT",
                    "depth_zone": "MIDGROUND",
                    "motion_action": "Listens with a closed mouth.",
                },
            ],
        }
    )
    packet = StoryPacket(
        episode_title="Episode", act_title="Act", scene_title="Scene", beat_title="Beat",
        goal="Goal", conflict="Conflict", required_change="Change", valid_speakers=("s1", "s2"),
        production_constraints={
            "speaker_bindings": [
                SpeakerBinding(speaker_key="s1", subject_index=1, character_label="Luca", audio_slot_index=1),
                SpeakerBinding(speaker_key="s2", subject_index=2, character_label="Alberto", audio_slot_index=2),
            ]
        },
    )
    spec = compile_llm_proposal(proposal, packet)
    result = project_h3_execution_prompt(spec)

    assert "speaks with genuine excitement" not in result.text.casefold()
    assert "shot purpose: reaction emphasis" in result.text.casefold()
    assert "director guidance:" in result.text.casefold()
    assert "blocking:" in result.text.casefold()
    assert spec.spatial_blocking[0].motion_action != "Speaks with genuine excitement."
