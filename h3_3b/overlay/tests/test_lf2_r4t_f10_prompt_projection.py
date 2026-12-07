from __future__ import annotations

import pytest

from h3_studio.planning.continuation_timeline import (
    build_continuation_prompt_timeline,
)
from h3_studio.planning.h3_execution_prompt import (
    project_h3_execution_prompt,
    validate_silent_h3_execution_prompt,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def _spec(*, dialogue: bool = False) -> ClipSpec:
    turns = (
        DialogueTurn(order=1, speaker_key="character-a", text="I found the light."),
    ) if dialogue else ()
    return ClipSpec(
        purpose="Continue the authored dramatic action.",
        story_intent="Character A moves through the harbor moment.",
        style="Warm stylized 3D animation.",
        continuity="Preserve the approved visual state.",
        camera="A stable medium tracking shot.",
        actions="Character A walks quietly along the stone path.",
        audio="Sea breeze, footsteps, and harbor water.",
        ending_state="Character A reaches the next bend with lips naturally closed.",
        bindings=(
            SpeakerBinding(
                speaker_key="character-a",
                subject_index=1,
                character_label="Character A",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="character-b",
                subject_index=2,
                character_label="Character B",
                picture_slot_indexes=(2,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=turns,
        first_speaker="character-a" if dialogue else None,
        last_speaker="character-a" if dialogue else None,
    )


def test_silent_projection_has_no_model_facing_speech_structures() -> None:
    result = project_h3_execution_prompt(
        _spec(),
        speaker_audio_tags={"character-a": "<Audio 1>", "character-b": "<Audio 2>"},
        environment_authority={"time_of_day": "late golden hour"},
        workflow_role="CONTINUE",
    )
    assert result.mode == "SILENT"
    assert "<Audio" not in result.text
    assert "(S1)" not in result.text
    assert "<d>" not in result.text
    assert result.active_audio_slots == ()
    validate_silent_h3_execution_prompt(result.text)


def test_silent_linter_blocks_speech_leak_but_allows_closed_lips() -> None:
    validate_silent_h3_execution_prompt("The visible subject's lips remain naturally closed.")
    with pytest.raises(ValueError, match="SILENT_EXECUTION_PROMPT_SPEECH_LEAK"):
        validate_silent_h3_execution_prompt("The subject says <d>[English] hello</d>.")


def test_speaking_projection_uses_only_active_audio_and_exact_line_once() -> None:
    result = project_h3_execution_prompt(
        _spec(dialogue=True),
        speaker_audio_tags={"character-a": "<Audio 1>"},
        workflow_role="CONTINUE",
    )
    assert result.active_speakers == ("character-a",)
    assert result.active_audio_slots == (1,)
    assert result.text.count("<d>[English] I found the light.</d>") == 1
    assert "<Audio 2>" not in result.text
    assert "(character-b)" not in result.text


def test_continuation_timeline_is_geometry_derived() -> None:
    timeline = build_continuation_prompt_timeline(
        fps=24,
        context_frames=22,
        effective_new_footage_sec=4.25,
        silent_head_sec=0.25,
    )
    assert timeline.sampled_duration_sec == 0.916667
    assert timeline.trimmed_context_sec == 0.916667
    assert timeline.dialogue_start_sampled_sec == 1.166667
    assert timeline.sampled_time_for_delivery(0.25) == 1.166667
