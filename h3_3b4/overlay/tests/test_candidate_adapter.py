from __future__ import annotations

import uuid

import pytest

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.workflows.injector import ReferenceInjection


@pytest.mark.asyncio
async def test_clip_spec_composes_into_existing_generation_boundary() -> None:
    spec = ClipSpec(
        purpose="advance",
        story_intent="They decide.",
        style="stylized",
        continuity="continue",
        camera="medium",
        actions="look",
        audio="dialogue",
        ending_state="decided",
        bindings=(
            SpeakerBinding(
                speaker_key="S-A",
                subject_index=1,
                character_label="Nova",
                picture_slot_indexes=(1,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="S-A", text="Go."),),
        first_speaker="S-A",
        last_speaker="S-A",
    )

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=123,
        output_prefix="video/clip_001/candidate_001",
        latent_prefix="latent/clip",
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=1,
                input_path="subject.png",
            ),
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=2,
                input_path="voice.wav",
            ),
        ),
    )

    assert request.seed == 123
    assert request.prompt_master_version == "pm-v2"
    assert request.references[1].slot_index == 2
    assert "<Audio 1>" in request.prompt
    assert "Nova" in request.prompt
    assert request.clip_spec_json["purpose"] == "advance"


@pytest.mark.asyncio
async def test_dialogue_split_plan_first_segment_survives_continuation_metadata() -> None:
    """Real production finding (LF2-R4T-F13, Clip 12, live Luca episode):
    segment_as_dialogue_turn() intentionally includes continuation-tracking
    fields (continuation_id/segment_index/segment_count/is_final) that
    DialogueTurn (extra="forbid") has no room for -- validating the full
    dict directly raised pydantic.ValidationError with "4 validation errors
    for DialogueTurn", failing every real Clip that needed a dialogue split
    (the very case Section J/S was meant to keep working)."""
    from h3_studio.production.speech_contract import build_dialogue_split_plan

    spec = ClipSpec(
        purpose="advance",
        story_intent="They decide.",
        style="stylized",
        continuity="continue",
        camera="medium",
        actions="look",
        audio="dialogue",
        ending_state="decided",
        bindings=(
            SpeakerBinding(
                speaker_key="S-A", subject_index=1, character_label="Nova",
                picture_slot_indexes=(1,), audio_slot_index=2,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="S-A", text="Go somewhere far away today, right now."),),
        first_speaker="S-A",
        last_speaker="S-A",
    )
    split_plan = build_dialogue_split_plan(spec, effective_new_footage_sec=1.5)
    object.__setattr__(spec, "_dialogue_split_plan", split_plan.model_dump(mode="json"))

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=123,
        output_prefix="video/clip_001/candidate_001",
        latent_prefix="latent/clip",
        references=(
            ReferenceInjection(slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="subject.png"),
            ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, input_path="voice.wav"),
        ),
    )
    first_segment_text = split_plan.segments[0].text
    assert request.clip_spec_json["dialogue_turns"][0]["text"] == first_segment_text
    assert "continuation_id" not in request.clip_spec_json["dialogue_turns"][0]

    # LF2-R4T-F15-G: the CURRENT segment's own planned ending must be
    # derived from segment 1's content, not the stale full-utterance
    # ending computed before the split projected dialogue_turns down to
    # just the first (non-final) segment.
    boundary = request.clip_spec_json["planned_ending_state"]["speaker_boundary"]
    assert boundary["last_speaker"] == "S-A"
    assert boundary["active_speaker_at_boundary"] is None
    assert boundary["all_mouths_closed_at_boundary"] is True


@pytest.mark.asyncio
async def test_clip_spec_adapter_rejects_unbound_audio_reference() -> None:
    spec = ClipSpec(
        purpose="advance",
        story_intent="intent",
        style="style",
        continuity="continuity",
        camera="camera",
        actions="actions",
        audio="audio",
        ending_state="ending",
        bindings=(
            SpeakerBinding(
                speaker_key="S-A",
                subject_index=1,
                character_label="Nova",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
    )

    with pytest.raises(ValueError, match="standalone audio"):
        await build_candidate_generation_request(
            clip_id=uuid.uuid4(),
            workflow_profile_id=uuid.uuid4(),
            spec=spec,
            seed=1,
            output_prefix="video/candidate",
            latent_prefix="latent/clip",
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE,
                    slot_index=1,
                    input_path="subject.png",
                ),
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.AUDIO,
                    slot_index=3,
                    input_path="unknown.wav",
                ),
            ),
        )


@pytest.mark.asyncio
async def test_preset_authority_skips_inactive_bound_voice_without_calling_it_unbound() -> None:
    spec = ClipSpec(
        purpose="observe",
        story_intent="Luca takes in the harbor.",
        style="cinematic",
        continuity="start",
        camera="medium",
        actions="look",
        audio="harbor ambience",
        ending_state="Luca moves toward town.",
        bindings=(
            SpeakerBinding(
                speaker_key="speaker_a",
                subject_index=1,
                character_label="Character A",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(),
    )
    references = (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="character_a.png",
            speaker_key=None,
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=2,
            input_path="character_b.png",
            speaker_key=None,
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="character_a.wav",
            speaker_key="speaker_a",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=2,
            input_path="character_b.wav",
            speaker_key="speaker_b",
        ),
    )

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/candidate",
        references=references,
    )

    assert {
        item.slot_index for item in request.references if item.slot_kind is ReferenceSlotKind.AUDIO
    } == set()
