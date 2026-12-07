"""LF2-R4T-PROMPT-CLOSURE-R2 regression fixtures.

Covers the exact SILENT_EXECUTION_PROMPT_SPEECH_LEAK false-positive class,
the no-replan deterministic-repair guarantee, present_subject_keys presence
filtering, and forensic-text-never-reaches-prompt closure.
"""

from __future__ import annotations

import uuid

import pytest

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.h3_execution_prompt import (
    H3PromptCompilationError,
    ResolvedExecutionIntent,
    project_h3_execution_prompt,
    resolve_execution_intent,
    validate_resolved_execution_intent,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.prompt_compilation import PromptCompilerInvariantFailed
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.story.packet import filter_environment_authority
from h3_studio.workflows.injector import ReferenceInjection


def _silent_spec(*, actions: str, audio: str) -> ClipSpec:
    return ClipSpec(
        purpose="observe",
        story_intent="Luca takes in the quiet harbor at dusk.",
        style="cinematic, late golden hour",
        continuity="continue the same authorized visual moment",
        camera="slow drift, medium shot",
        actions=actions,
        audio=audio,
        ending_state="Luca remains still, watching the water.",
        bindings=(
            SpeakerBinding(
                speaker_key="luca",
                subject_index=1,
                character_label="Luca",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(),
        intentional_vocal_events=(),
    )


def test_silent_visual_prose_without_vocal_direction_compiles() -> None:
    """Visual/environmental prose remains valid when it contains no vocal
    direction. Ambient human conversation is intentionally not allowed in a
    NO_DIALOGUE execution prompt.
    """

    spec = _silent_spec(
        actions=(
            "Luca leans on the railing and remains silent, simply watching "
            'the water; a faded sign reads "Fresh Bread" on a nearby stall.'
        ),
        audio="Ambient harbor air; footsteps and water in the distance.",
    )

    result = project_h3_execution_prompt(spec)
    assert result.mode == "SILENT"
    assert "<d>" not in result.text
    assert "<Audio" not in result.text


def test_silent_positive_speech_direction_is_rejected_before_h3() -> None:
    spec = _silent_spec(
        actions="Luca speaks with genuine excitement while the camera pushes in.",
        audio="Harbor water and dry grass in the breeze.",
    )
    with pytest.raises(H3PromptCompilationError, match="SILENT_EXECUTION_PROMPT_SPEECH_LEAK"):
        project_h3_execution_prompt(spec)


def test_resolve_execution_intent_silent_has_no_exact_dialogue() -> None:
    spec = _silent_spec(
        actions="Luca watches the harbor in silence.",
        audio="Harbor water and dry grass in the breeze.",
    )
    intent = resolve_execution_intent(spec)
    assert isinstance(intent, ResolvedExecutionIntent)
    assert intent.mode == "SILENT"
    assert intent.has_exact_dialogue is False
    assert intent.speech == ""


def test_resolved_execution_intent_required_speech_with_no_dialogue_blocks_compile() -> None:
    """LF2-R4T-F15-G final contradiction gate: REQUIRED speech with no exact
    dialogue must never reach H3 submission -- NO SUBMISSION, per the
    repair brief's explicit rule."""
    spec = _silent_spec(
        actions="Luca watches the harbor in silence.",
        audio="Harbor water and dry grass in the breeze.",
    )
    with pytest.raises(H3PromptCompilationError, match="RESOLVED_EXECUTION_INTENT_CONTRADICTION"):
        project_h3_execution_prompt(spec, speech_requirement="REQUIRED")


def test_resolved_execution_intent_forbidden_speech_with_dialogue_blocks_compile() -> None:
    spec = ClipSpec(
        purpose="p", story_intent="s", style="st", continuity="c", camera="cam",
        actions="a", audio="au", ending_state="e",
        bindings=(
            SpeakerBinding(
                speaker_key="a", subject_index=1, character_label="A",
                picture_slot_indexes=(1,), audio_slot_index=1,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Hello there."),),
        first_speaker="a", last_speaker="a",
    )
    with pytest.raises(H3PromptCompilationError, match="RESOLVED_EXECUTION_INTENT_CONTRADICTION"):
        project_h3_execution_prompt(spec, speech_requirement="FORBIDDEN")


def test_resolved_intent_gate_catches_mouth_closed_and_active_speaker_contradiction() -> None:
    intent = ResolvedExecutionIntent(
        story_action="They stand together.", camera="static medium shot",
        continuity="all mouths were closed at the previous boundary; speaker s1 was mid-utterance at the previous boundary",
        audio_policy="ambience", mode="SILENT",
    )
    spec = _silent_spec(actions="They stand together.", audio="ambience")
    errors = validate_resolved_execution_intent(intent, spec, speech_requirement="OPTIONAL")
    assert any("MOUTH_CLOSED_AND_ACTIVE_SPEAKER" in error for error in errors)


def test_speech_previous_ending_uses_positive_whitelist_not_raw_dict_dump() -> None:
    """LF2-R4T-F15-G: the SPEECH branch previously dumped every key of
    ``previous_approved_ending`` verbatim via ``_authority_text`` (a raw
    ``key=value`` join over a Mapping.items() sort, including nested dicts
    like ``story_state`` rendered as a literal Python dict repr) -- the
    exact contamination class described in the repair brief ("This
    establishes the happy together state required for the beat's exit
    condition" reaching the model-facing prompt). It must now use a
    positive whitelist: safe continuity facts survive, story_state/
    internal IDs/hashes never do."""
    spec = ClipSpec(
        purpose="advance",
        story_intent="Continue.",
        style="cinematic",
        continuity="continue",
        camera="medium",
        actions="They talk.",
        audio="ambience",
        ending_state="scene holds",
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="Luca",
                picture_slot_indexes=(1,), audio_slot_index=1,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="One more thing."),),
        first_speaker="s1",
        last_speaker="s1",
    )
    result = project_h3_execution_prompt(
        spec,
        previous_approved_ending={
            "description": "Luca leans on the harbor rail.",
            "environment_state": {"time_of_day": "late golden hour"},
            "camera_state": {"description": "slow lateral drift"},
            "continuity_notes": "same continuous harbor scene",
            "story_state": {
                "purpose": "This establishes the happy together state required for the beat's exit condition.",
                "beat_id": "fb4d61d0-7f89-4bd9-8a2c-455c7d7aa349",
                "scene_id": "some-internal-scene-id",
            },
            "source_clip_id": "d7ccaea6-dc69-4f4b-9b74-883adfa69a4d",
            "source_candidate_id": "7c5d40cc-fef8-44f2-a488-d074fb14fc09",
            "confirmation_mode": "HUMAN_CONFIRMED_RENDERED",
        },
    )
    assert "late golden hour" in result.text
    assert "slow lateral drift" in result.text
    assert "same continuous harbor scene" in result.text
    assert "happy together state" not in result.text
    assert "exit condition" not in result.text
    assert "fb4d61d0-7f89-4bd9-8a2c-455c7d7aa349" not in result.text
    assert "d7ccaea6-dc69-4f4b-9b74-883adfa69a4d" not in result.text
    assert "story_state" not in result.text


def test_silent_previous_ending_projects_physical_state_only() -> None:
    spec = _silent_spec(
        actions="Luca watches the harbor in silence.",
        audio="Harbor water and dry grass in the breeze.",
    )
    result = project_h3_execution_prompt(
        spec,
        previous_approved_ending={
            "character_states": {
                "s1": {
                    "pose": "leaning on the rail",
                    "speech_state": "speaking at the clip boundary",
                    "mouth_state": "open/articulating at the clip boundary",
                }
            },
            "speaker_boundary": {
                "active_speaker_at_boundary": "s1",
                "all_mouths_closed_at_boundary": False,
            },
        },
    )
    assert "leaning on the rail" in result.text
    assert "speech_state" not in result.text
    assert "mouth_state" not in result.text
    assert "active_speaker_at_boundary" not in result.text
    assert "speaking at the clip boundary" not in result.text


def test_silent_advisory_continuity_speech_reference_is_projected_away() -> None:
    spec = _silent_spec(
        actions="Luca watches the harbor in silence.",
        audio="Harbor water and dry grass in the breeze.",
    ).model_copy(update={"continuity": "Continue while Luca is speaking."})
    result = project_h3_execution_prompt(spec)
    assert "Continue while Luca is speaking" not in result.text
    assert "Preserve physical positions, environment, and camera continuity only." in result.text


def test_structural_leak_still_rejected() -> None:
    """The narrowed validator must still catch actual model-facing speech
    structures if a code regression ever reintroduces them into SILENT mode.
    """
    with pytest.raises(H3PromptCompilationError, match="SILENT_EXECUTION_PROMPT_SPEECH_LEAK"):
        from h3_studio.planning.h3_execution_prompt import validate_silent_h3_execution_prompt

        validate_silent_h3_execution_prompt("subject_definitions:\nsome text <Audio 1> more text")


def test_narrated_dialogue_leak_is_rejected() -> None:
    """LF2-R4T-F12 live-run finding: the LLM can narrate exact dialogue as
    free-form prose ("Luca speaks... 'You're here!'") instead of using
    dialogue_turns. That text flowed verbatim into a real compiled SILENT
    prompt and H3 actually vocalized it on the live Luca episode (confirmed
    via Whisper: transcript matched the narrated quote exactly,
    no_speech_prob=0.08). A speech verb immediately followed by a quoted
    line is the distinguishing signal -- narrower than banning all quotes,
    so it must not reject legitimate quoted signage or ambient background
    chatter (see test_silent_leak_regression_ordinary_prose_now_compiles
    above, which this must continue to leave untouched).
    """
    spec = _silent_spec(
        actions=(
            "Luca steps back from the hug and looks at Alberto with visible joy."
        ),
        audio=(
            "Ambience of distant harbor water and gentle evening wind. Luca speaks "
            "first with immediate warmth: 'You're here!' Alberto responds instantly "
            "with playful confidence: 'Obviously!'"
        ),
    )
    with pytest.raises(H3PromptCompilationError, match="SILENT_EXECUTION_PROMPT_SPEECH_LEAK"):
        project_h3_execution_prompt(spec)

    # The exact string that must remain exempt (R2's own ambient-vendor case).
    result = project_h3_execution_prompt(
        _silent_spec(
            actions="Luca leans on the railing, watching the water.",
            audio='Ambient market chatter; a vendor calls out, "Fresh bread!" in the distance.',
        )
    )
    assert result.mode == "SILENT"


def _spec_with_no_replan_guard() -> ClipSpec:
    return _silent_spec(
        actions="Luca stands quietly at the rail.",
        audio="Sea breeze, footsteps, and harbor water.",
    )


@pytest.mark.asyncio
async def test_prompt_compile_no_replan_on_deterministic_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A prompt-compile failure must never trigger another LLM planning call.

    project_h3_execution_prompt is pure and deterministic, so simulate a
    transient failure by monkeypatching it to fail once then succeed, and
    prove no LLM-planning entrypoint is touched by build_candidate_generation_request.
    """

    spec = _spec_with_no_replan_guard()
    calls = {"llm_planning": 0, "compile": 0}

    def _spy_llm_planning(*_args: object, **_kwargs: object) -> None:  # pragma: no cover - must never run
        calls["llm_planning"] += 1
        raise AssertionError("LLM planning must not be called during prompt-compile repair")

    monkeypatch.setattr(
        "h3_studio.planning.service.PlanningService.plan", _spy_llm_planning, raising=False
    )

    original = project_h3_execution_prompt

    def _flaky_once(*args: object, **kwargs: object):
        calls["compile"] += 1
        if calls["compile"] == 1:
            raise H3PromptCompilationError("SIMULATED_TRANSIENT_FAILURE")
        return original(*args, **kwargs)

    monkeypatch.setattr(
        "h3_studio.planning.candidate_adapter.project_h3_execution_prompt", _flaky_once
    )

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="luca.png"
            ),
        ),
    )

    assert calls["compile"] == 2
    assert calls["llm_planning"] == 0
    assert request.quality_gate_json["h3_execution_prompt_compile_attempts"] == 2
    assert request.quality_gate_json["silent_execution_profile"] == {
        "mode": "SILENT",
        "speech_contract": "SILENT",
        "active_speakers": [],
        "active_audio_slots": [],
        "voice_reference_activation": "NONE",
        "visual_reference_activation": "PICTURE_ONLY",
        "previous_ending_projection": "PHYSICAL_ENVIRONMENT_ONLY",
    }
    assert any(
        "non-determinism" in warning
        for warning in request.quality_gate_json.get("warnings", [])
    )


@pytest.mark.asyncio
async def test_prompt_compile_terminal_failure_is_system_blocked_not_replanned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = _spec_with_no_replan_guard()
    calls = {"llm_planning": 0, "compile": 0}

    def _spy_llm_planning(*_args: object, **_kwargs: object) -> None:  # pragma: no cover
        calls["llm_planning"] += 1
        raise AssertionError("LLM planning must not be called on terminal prompt-compile failure")

    monkeypatch.setattr(
        "h3_studio.planning.service.PlanningService.plan", _spy_llm_planning, raising=False
    )

    def _always_fails(*_args: object, **_kwargs: object):
        calls["compile"] += 1
        raise H3PromptCompilationError("SIMULATED_PERSISTENT_FAILURE")

    monkeypatch.setattr(
        "h3_studio.planning.candidate_adapter.project_h3_execution_prompt", _always_fails
    )

    with pytest.raises(PromptCompilerInvariantFailed, match="SYSTEM_BLOCKED") as excinfo:
        await build_candidate_generation_request(
            clip_id=uuid.uuid4(),
            workflow_profile_id=uuid.uuid4(),
            spec=spec,
            seed=1,
            output_prefix="video/candidate",
            latent_prefix="latent/clip",
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="luca.png"
                ),
            ),
        )

    assert calls["compile"] == 2
    assert calls["llm_planning"] == 0
    assert excinfo.value.code == "PROMPT_COMPILER_INVARIANT_FAILED"


def _two_character_bindings() -> tuple[SpeakerBinding, ...]:
    return (
        SpeakerBinding(
            speaker_key="luca",
            subject_index=1,
            character_label="Luca",
            picture_slot_indexes=(),
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="alberto",
            subject_index=2,
            character_label="Alberto",
            picture_slot_indexes=(),
            audio_slot_index=2,
        ),
    )


def _two_char_references() -> tuple[ReferenceInjection, ...]:
    return (
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="luca.png",
            subject_key="luca",
            speaker_key="luca",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=2,
            input_path="alberto.png",
            subject_key="alberto",
            speaker_key="alberto",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
            input_path="luca.wav",
            speaker_key="luca",
        ),
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=2,
            input_path="alberto.wav",
            speaker_key="alberto",
        ),
    )


@pytest.mark.asyncio
async def test_present_subject_keys_defaults_to_full_roster_legacy_behavior() -> None:
    """A ClipSpec that never sets present_subject_keys must behave exactly
    as before this milestone: every bound character is treated as present.
    """
    spec = ClipSpec(
        purpose="observe",
        story_intent="Both stand on the dock.",
        style="cinematic",
        continuity="continue",
        camera="wide",
        actions="They stand together, silent.",
        audio="harbor ambience",
        ending_state="Both remain.",
        bindings=_two_character_bindings(),
    )
    assert set(spec.present_subject_keys) == {"luca", "alberto"}

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=_two_char_references(),
    )
    injected_picture_speakers = {
        item.speaker_key
        for item in request.references
        if item.slot_kind is ReferenceSlotKind.PICTURE
    }
    assert injected_picture_speakers == {"luca", "alberto"}


@pytest.mark.asyncio
async def test_present_subject_keys_excludes_absent_character_picture() -> None:
    """Luca alone, silent: Alberto is bound (full roster) but not present --
    his picture reference must not be injected, and materialize_picture_authority
    must not require resolving one for him.
    """
    spec = ClipSpec(
        purpose="observe",
        # LF2-R4T-F14-G-R: purpose/story_intent now reach the compiled
        # prompt (detailed_description); naming an absent character here
        # would trip project_h3_execution_prompt's own
        # ABSENT_CHARACTER_IDENTITY_LEAK_IN_DRAMATIC_OBJECTIVE guard. Refer
        # to the absence generically, matching real authoring guidance for
        # visually-facing fields, while preserving this test's original
        # intent unchanged (the absent character's name/picture must never
        # reach the prompt).
        story_intent="Luca is alone; the other character has not arrived yet.",
        style="cinematic",
        continuity="continue",
        camera="medium",
        actions="Luca waits alone at the rail.",
        audio="harbor ambience",
        ending_state="Luca remains, waiting.",
        bindings=_two_character_bindings(),
        present_subject_keys=("luca",),
    )
    assert spec.present_subject_keys == ("luca",)

    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=_two_char_references(),
    )
    injected_picture_speakers = {
        item.speaker_key
        for item in request.references
        if item.slot_kind is ReferenceSlotKind.PICTURE
    }
    assert injected_picture_speakers == {"luca"}
    injected_audio_speakers = {
        item.speaker_key for item in request.references if item.slot_kind is ReferenceSlotKind.AUDIO
    }
    assert injected_audio_speakers == set()

    # Regression: the absent character must not get a <Subject N> tag either
    # -- claiming a Subject with no injected Picture reference is exactly
    # what the reference-authority parity check (voice_authority.py) rejects
    # (discovered via the real R1/R2 ComfyUI acceptance run for this milestone).
    assert "Alberto" not in request.prompt
    assert "<Subject 2>" not in request.prompt
    assert "Luca" in request.prompt

    # Full end-to-end parity (against a real injected ComfyUI API graph) is
    # exercised by scripts/lf2_r4t_prompt_closure_r2_real_r1_r2.py; here we
    # only prove the absent character never generates a parity claim at all
    # (an empty api_prompt makes even the *present* character's picture
    # "not found", which is expected and not the regression under test).
    from h3_studio.production.voice_authority import build_reference_authority_evidence

    compiled_spec = ClipSpec.model_validate(request.clip_spec_json)
    evidence = build_reference_authority_evidence(
        compiled_spec, request.references, {}, request.prompt
    )
    assert not any("Subject 2" in str(err) for err in evidence["errors"])


def test_active_speaker_must_be_present_subject_rejected() -> None:
    with pytest.raises(ValueError, match="active speaker"):
        ClipSpec(
            purpose="observe",
            story_intent="Alberto speaks though not marked present.",
            style="cinematic",
            continuity="continue",
            camera="medium",
            actions="Alberto speaks from off-frame.",
            audio="harbor ambience",
            ending_state="Scene continues.",
            bindings=_two_character_bindings(),
            present_subject_keys=("luca",),
            dialogue_turns=(
                __import__("h3_studio.production.speaker_binding", fromlist=["DialogueTurn"]).DialogueTurn(
                    order=1, speaker_key="alberto", text="Wait for me."
                ),
            ),
            first_speaker="alberto",
            last_speaker="alberto",
        )


@pytest.mark.asyncio
async def test_forensic_text_never_reaches_prompt_or_evidence() -> None:
    """A pydantic-error-derived _debug_legacy_validation_error field must
    never appear in prompt text, and legitimate whitelisted fields must
    still pass through filter_environment_authority.
    """
    raw_ending_state = {
        "description": "kitchen at dusk",
        "_debug_legacy_validation_error": (
            "3 validation errors for ClipSpec\nactions\n  Field required "
            "[type=missing, input_value={...}, input_type=dict]"
        ),
    }
    filtered = filter_environment_authority(raw_ending_state)
    assert "_debug_legacy_validation_error" not in filtered
    assert filtered["description"] == "kitchen at dusk"

    packet = StoryPacket.model_construct(
        previous_actual_ending_state=raw_ending_state, valid_speakers=("luca",)
    )
    spec = _silent_spec(
        actions="Luca stands quietly at the rail.",
        audio="Sea breeze, footsteps, and harbor water.",
    )
    request = await build_candidate_generation_request(
        clip_id=uuid.uuid4(),
        workflow_profile_id=uuid.uuid4(),
        spec=spec,
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=(
            ReferenceInjection(
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="luca.png"
            ),
        ),
        packet=packet,
    )
    assert "_debug_legacy_validation_error" not in request.prompt
    assert "validation error" not in request.prompt.lower()
    assert "_debug_legacy_validation_error" not in (request.quality_gate_json.get("prompt_blocks") or [])
