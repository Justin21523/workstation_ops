from __future__ import annotations

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.quality_gate import (
    validate_clip_quality,
    validate_execution_prompt_temporal_leak,
    validate_intra_clip_temporal_continuity,
)
from h3_studio.planning.schemas import ClipSpec, PlannedEndingState, StoryPacket
from h3_studio.production.speaker_binding import SpeakerBinding
from h3_studio.production.voice_authority import (
    build_reference_authority_evidence,
    materialize_picture_authority,
)
from h3_studio.workflows.injector import ReferenceInjection


def _spec(*, purpose: str = "A meaningful silent bridge") -> ClipSpec:
    return ClipSpec(
        purpose=purpose,
        story_intent="Character A notices the harbor and gathers courage.",
        style="Stylized 3D, late golden-hour afternoon.",
        continuity="Opening shot; one continuous moment.",
        camera="A steady medium shot.",
        actions="Character A pauses, grips the satchel, and looks toward town.",
        audio="Harbor water and a soft sea breeze.",
        ending_state="Character A is ready to take the first step.",
        planned_ending_state=PlannedEndingState(
            description="Character A is ready to take the first step.",
            character_states={"S-A": {"motion_state": "paused"}},
            environment_state={
                "location": "harbor",
                "time_of_day": "late golden hour",
                "lighting_phase": "golden hour",
            },
            camera_state={"framing": "medium"},
            story_state={"progress": "gathers courage"},
            continuity_notes="Continue the harbor geography.",
            speaker_boundary={"first_speaker": None, "last_speaker": None},
        ),
        bindings=(
            SpeakerBinding(
                speaker_key="S-A",
                subject_index=1,
                character_label="Character A",
                audio_slot_index=1,
            ),
        ),
    )


def _references() -> tuple[ReferenceInjection, ...]:
    return (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="refs/character-a.png",
            subject_key="Character A",
            entity_key="Character A",
        ),
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode A",
        act_title="Act A",
        scene_title="Scene A",
        beat_title="Beat A",
        goal="Advance the beat",
        conflict="Hesitation",
        required_change="Character A begins moving forward",
        current_temporal_authority={
            "time_of_day": "late golden hour",
            "lighting_phase": "golden hour",
            "location": "harbor",
        },
        clip_planning_envelope={"temporal_transition_authorized": False},
    )


def test_silent_clip_uses_compact_prompt_and_keeps_picture_authority() -> None:
    spec = materialize_picture_authority(_spec(), _references())
    assert spec.bindings[0].picture_slot_indexes == (1,)

    result = PromptMaster().format_to_result(
        spec,
        picture_authority_required=True,
        current_temporal_authority=_packet().current_temporal_authority,
    )
    blocks = {block.key: block.content for block in result.blocks}
    assert "<Picture 1>" in blocks["global_reference_definitions"]
    assert "<Picture 1>" in blocks["subject_definitions"]
    assert "At every change of speaker" not in blocks["speaker_handoff_protocol"]
    assert "SILENT ACTION STATE:" in blocks["action_dialogue_timeline"]


def test_missing_picture_authority_is_fail_closed() -> None:
    spec = _spec()
    try:
        materialize_picture_authority(spec, ())
    except ValueError as exc:
        assert "ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY" in str(exc)
    else:
        raise AssertionError("missing Picture authority must block production")


def test_reference_prompt_and_injector_parity_is_checked() -> None:
    spec = materialize_picture_authority(_spec(), _references())
    api = {"1": {"class_type": "LoadImage", "inputs": {"image": "refs/other.png"}}}
    evidence = build_reference_authority_evidence(
        spec,
        _references(),
        api,
        "<Picture 1> = Character A's fixed visual identity.",
    )
    assert evidence["valid"] is False
    assert any("REFERENCE_AUTHORITY_PARITY" in error for error in evidence["errors"])


def test_placeholder_purpose_is_blocked() -> None:
    report = validate_clip_quality(_spec(purpose="ClipSpec"), _packet())
    assert report.passed is False
    assert any(
        "GENERIC_OR_MISSING_CLIP_PURPOSE" in issue
        for issue in report.stages["CLIP_PURPOSE"].issues
    )


def test_future_temporal_arc_never_enters_execution_prompt() -> None:
    spec = materialize_picture_authority(_spec(), _references())
    prompt = PromptMaster().format(
        spec,
        picture_authority_required=True,
        current_temporal_authority=_packet().current_temporal_authority,
    )
    assert "late golden-hour" in prompt
    assert "night" not in prompt.casefold()
    assert validate_execution_prompt_temporal_leak(prompt, _packet()) == []

    errors = validate_execution_prompt_temporal_leak(
        prompt + " The lighting becomes moonlit night.", _packet()
    )
    assert errors and "FUTURE_TEMPORAL_CONTEXT_LEAK" in errors[0]


def test_intra_clip_temporal_gate_blocks_structured_jump() -> None:
    spec = _spec().model_copy(
        update={
            "planned_ending_state": PlannedEndingState(
                description="The character is still present.",
                environment_state={
                    "location": "harbor",
                    "time_of_day": "night",
                    "lighting_phase": "night",
                },
            )
        }
    )
    report = validate_clip_quality(spec, _packet())
    assert report.passed is False
    assert any("INTRA_CLIP_TEMPORAL_BREAK" in issue for issue in report.hard_errors)


def test_astronomy_subject_does_not_count_as_temporal_jump() -> None:
    spec = _spec().model_copy(
        update={
            "actions": "Luca excitedly explains how he studied a comet at school.",
            "ending_state": "The boys remain together in the late golden-hour harbor light.",
        }
    )
    assert validate_intra_clip_temporal_continuity(spec, _packet()) == []
