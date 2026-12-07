from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
)
from h3_studio.production.speaker_binding import (
    DialogueTurn,
    SpeakerBinding,
    SpeakerBindingError,
    SpeakerPromptPlan,
    build_speaker_safe_generation_request,
    format_speaker_locked_prompt,
    resolve_effective_speaker_audio_tags,
    select_speaker_aware_references,
)
from h3_studio.workflows.injector import ReferenceInjection


def _binding(
    *,
    speaker: str,
    subject: int,
    character: str,
    picture: int,
    audio: int,
) -> SpeakerBinding:
    return SpeakerBinding(
        speaker_key=speaker,
        subject_index=subject,
        character_label=character,
        picture_slot_indexes=(picture,),
        audio_slot_index=audio,
    )


def _reference(
    kind: ReferenceSlotKind,
    slot: int,
    path: str,
) -> ReferenceInjection:
    return ReferenceInjection(
        slot_kind=kind,
        slot_index=slot,
        input_path=path,
    )


def _plan(
    *turns: DialogueTurn,
    auxiliary_audio_slots: tuple[int, ...] = (),
    allowed_video_audio_slots: tuple[int, ...] = (),
) -> SpeakerPromptPlan:
    return SpeakerPromptPlan(
        bindings=(
            _binding(
                speaker="A",
                subject=1,
                character="Nova",
                picture=1,
                audio=1,
            ),
            _binding(
                speaker="B",
                subject=2,
                character="Milo",
                picture=2,
                audio=2,
            ),
        ),
        dialogue_turns=turns,
        style="Warm stylized animation.",
        continuity=("Continue from the approved canonical ending."),
        story_intent="The friends discuss the next move.",
        camera="One continuous medium two-shot.",
        actions=("Both characters remain visible and react naturally."),
        audio="Clean dialogue with minimal ambience.",
        ending_state=("Both mouths are closed at the final boundary."),
        auxiliary_audio_slots=auxiliary_audio_slots,
        allowed_video_audio_slots=(allowed_video_audio_slots),
    )


def _all_character_references() -> tuple[
    ReferenceInjection,
    ...,
]:
    return (
        _reference(
            ReferenceSlotKind.PICTURE,
            1,
            "project/nova.png",
        ),
        _reference(
            ReferenceSlotKind.PICTURE,
            2,
            "project/milo.png",
        ),
        _reference(
            ReferenceSlotKind.AUDIO,
            1,
            "project/nova_voice.wav",
        ),
        _reference(
            ReferenceSlotKind.AUDIO,
            2,
            "project/milo_voice.wav",
        ),
    )


def test_single_speaker_keeps_visuals_but_only_active_voice() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="B",
            text="We should go now.",
        )
    )

    selected = select_speaker_aware_references(
        _all_character_references(),
        plan,
    )

    selected_keys = {(item.slot_kind, item.slot_index) for item in selected}

    assert (
        ReferenceSlotKind.PICTURE,
        1,
    ) in selected_keys
    assert (
        ReferenceSlotKind.PICTURE,
        2,
    ) in selected_keys

    assert (
        ReferenceSlotKind.AUDIO,
        2,
    ) in selected_keys

    assert (
        ReferenceSlotKind.AUDIO,
        1,
    ) not in selected_keys


def test_two_speakers_keep_both_character_voices() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="Ready?",
        ),
        DialogueTurn(
            order=2,
            speaker_key="B",
            text="Ready.",
        ),
    )

    selected = select_speaker_aware_references(
        _all_character_references(),
        plan,
    )

    audio_slots = {
        item.slot_index for item in selected if item.slot_kind is ReferenceSlotKind.AUDIO
    }

    assert audio_slots == {1, 2}


def test_active_speaker_requires_its_voice_reference() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="B",
            text="This line needs my voice.",
        )
    )

    references = tuple(
        item
        for item in _all_character_references()
        if not (item.slot_kind is ReferenceSlotKind.AUDIO and item.slot_index == 2)
    )

    with pytest.raises(
        SpeakerBindingError,
        match="active speaker voice reference missing",
    ):
        select_speaker_aware_references(
            references,
            plan,
        )


def test_unbound_standalone_audio_is_rejected_by_default() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="No mystery voices.",
        )
    )

    references = (
        *_all_character_references(),
        _reference(
            ReferenceSlotKind.AUDIO,
            3,
            "project/mystery_voice.wav",
        ),
    )

    with pytest.raises(
        SpeakerBindingError,
        match="not bound to a speaker",
    ):
        select_speaker_aware_references(
            references,
            plan,
        )


def test_explicit_auxiliary_audio_is_preserved() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="Keep the ambience.",
        ),
        auxiliary_audio_slots=(3,),
    )

    references = (
        *_all_character_references(),
        _reference(
            ReferenceSlotKind.AUDIO,
            3,
            "project/room_tone.wav",
        ),
    )

    selected = select_speaker_aware_references(
        references,
        plan,
    )

    audio_slots = {
        item.slot_index for item in selected if item.slot_kind is ReferenceSlotKind.AUDIO
    }

    assert audio_slots == {1, 3}


def test_paired_video_audio_requires_explicit_opt_in() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="No hidden paired speech.",
        )
    )

    references = (
        *_all_character_references(),
        _reference(
            ReferenceSlotKind.VIDEO_AUDIO,
            1,
            "project/motion_with_audio.mp4",
        ),
    )

    with pytest.raises(
        SpeakerBindingError,
        match="explicit speaker-safe opt-in",
    ):
        select_speaker_aware_references(
            references,
            plan,
        )


def test_formatter_expands_active_mouth_and_closed_listener() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="That wheel moved.",
            delivery=("concerned", "quiet"),
        )
    )

    prompt = format_speaker_locked_prompt(plan)

    assert "<Subject 1>" in prompt
    assert "Nova" in prompt
    assert "A" in prompt
    assert "<Audio 1>" in prompt

    assert "ONLY the physical mouth belonging to <Subject 1> / Nova articulates this line" in prompt

    assert "Milo's own lips remain CLOSED." in prompt

    assert "Milo's own jaw does NOT articulate speech." in prompt

    assert "Milo's own mouth does NOT form syllables." in prompt

    assert "<Audio 2> =" not in prompt


def test_formatter_generates_explicit_speaker_handoff() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="Are you sure?",
        ),
        DialogueTurn(
            order=2,
            speaker_key="B",
            text="Absolutely.",
        ),
    )

    prompt = format_speaker_locked_prompt(plan)

    assert "SPEAKER HANDOFF:" in prompt
    assert "Nova's own physical mouth closes completely." in prompt
    assert "Milo / B now becomes the only active speaker." in prompt

    assert "<d>[English] Are you sure?</d>" in prompt
    assert "<d>[English] Absolutely.</d>" in prompt


def test_unknown_dialogue_speaker_is_rejected() -> None:
    with pytest.raises(
        ValidationError,
        match="unknown speaker",
    ):
        _plan(
            DialogueTurn(
                order=1,
                speaker_key="UNKNOWN",
                text="This must fail.",
            )
        )


def test_duplicate_audio_binding_is_rejected() -> None:
    with pytest.raises(
        ValidationError,
        match="audio slots must be unique",
    ):
        SpeakerPromptPlan(
            bindings=(
                _binding(
                    speaker="A",
                    subject=1,
                    character="Nova",
                    picture=1,
                    audio=1,
                ),
                _binding(
                    speaker="B",
                    subject=2,
                    character="Milo",
                    picture=2,
                    audio=1,
                ),
            ),
            style="Style.",
            continuity="Continuity.",
            story_intent="Story.",
            camera="Camera.",
            actions="Actions.",
            audio="Audio.",
            ending_state="Ending.",
        )


def test_generation_request_composition_filters_voice_and_replaces_prompt() -> None:
    base = CandidateGenerationRequest(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        prompt="unsafe free-form placeholder",
        seed=123,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=_all_character_references(),
    )

    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="B",
            text="Only I should speak.",
        )
    )

    result = build_speaker_safe_generation_request(
        base,
        plan,
    )

    assert result.clip_id == base.clip_id
    assert result.seed == base.seed

    assert result.prompt != "unsafe free-form placeholder"

    audio_slots = {
        item.slot_index for item in result.references if item.slot_kind is ReferenceSlotKind.AUDIO
    }

    # Stable physical binding remains workflow Audio slot 2.
    assert audio_slots == {2}

    # Since it is the only active standalone audio, H3 presents
    # that physical Audio 2 reference as runtime <Audio 1>.
    assert "<Audio 1> = Milo's fixed voice identity" in result.prompt

    assert "<Audio 2> =" not in result.prompt

    assert "<Subject 2> is Milo, identified by <Picture 2>." in result.prompt

    assert (
        "ONLY the physical mouth belonging to "
        "<Subject 2> / Milo articulates this line" in result.prompt
    )

    assert "Screen position does NOT determine speaker identity." in result.prompt


def test_speaker_binding_is_generic_not_character_hardcoded() -> None:
    prompt = format_speaker_locked_prompt(
        _plan(
            DialogueTurn(
                order=1,
                speaker_key="A",
                text="Generic mapping works.",
            )
        )
    )

    assert "Nova" in prompt
    assert "Milo" in prompt

    assert "Luca" not in prompt
    assert "Alberto" not in prompt


def test_s2_only_physical_audio_slot_two_becomes_runtime_audio_one() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="B",
            text="Only B speaks.",
        )
    )

    selected = select_speaker_aware_references(
        _all_character_references(),
        plan,
    )

    physical_audio_slots = {
        item.slot_index for item in selected if item.slot_kind is ReferenceSlotKind.AUDIO
    }

    assert physical_audio_slots == {2}

    tags = resolve_effective_speaker_audio_tags(
        selected,
        plan,
    )

    assert tags == {
        "B": "<Audio 1>",
    }


def test_two_active_speakers_keep_runtime_audio_one_and_two() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="A",
            text="First.",
        ),
        DialogueTurn(
            order=2,
            speaker_key="B",
            text="Second.",
        ),
    )

    selected = select_speaker_aware_references(
        _all_character_references(),
        plan,
    )

    tags = resolve_effective_speaker_audio_tags(
        selected,
        plan,
    )

    assert tags == {
        "A": "<Audio 1>",
        "B": "<Audio 2>",
    }


def test_formatter_keeps_identity_stable_across_position_changes() -> None:
    plan = _plan(
        DialogueTurn(
            order=1,
            speaker_key="B",
            text="I remain the same speaker wherever I move.",
        )
    )

    prompt = format_speaker_locked_prompt(plan)

    assert "<Subject 1> is Nova, identified by <Picture 1>." in prompt

    assert "<Subject 2> is Milo, identified by <Picture 2>." in prompt

    assert (
        "Characters may move, cross paths, change sides, "
        "or exchange left/right positions as required "
        "by the scene." in prompt
    )

    assert (
        "Screen position never changes Subject identity, "
        "Speaker ID, voice identity, body identity, "
        "or physical mouth identity." in prompt
    )

    assert "ONLY the physical mouth belonging to <Subject 2> / Milo articulates this line" in prompt

    assert (
        "<Subject 1> keeps the visual identity from "
        "<Picture 1>, regardless of current screen position." in prompt
    )

    assert "Do NOT use screen position to redefine Subject identity." in prompt

    assert "RIGHT-side Milo body" not in prompt
    assert "LEFT-side Nova body" not in prompt
