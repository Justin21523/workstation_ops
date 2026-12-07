"""Tests for H3 execution timeline materialization, metadata sanitization, and audit rules."""

from __future__ import annotations

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.h3_execution_prompt import (
    project_h3_execution_prompt,
)
from h3_studio.planning.h3_prompt_contract_audit import build_h3_prompt_contract_audit
from h3_studio.planning.schemas import ClipSpec, LLMClipProposal, StoryPacket
from h3_studio.planning.target_timeline import materialize_target_timeline
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def _single_speaker_spec() -> ClipSpec:
    return ClipSpec(
        purpose="confide",
        story_intent="Luca confides a secret.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium shot",
        actions="Luca looks across the harbor before speaking.",
        audio="Harbor water and light wind under the dialogue.",
        ending_state="Luca turns slightly away and remains still.",
        bindings=(
            SpeakerBinding(
                speaker_key="s1",
                subject_index=1,
                character_label="Luca",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="Twice. Twice? Probably."),
        ),
    )


def _multi_speaker_spec() -> ClipSpec:
    return ClipSpec(
        purpose="debate",
        story_intent="Luca and Alberto disagree.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium two-shot",
        actions="Luca challenges Alberto, who answers back immediately.",
        audio="Harbor water and light wind under the dialogue.",
        ending_state="Alberto finishes speaking; both hold composition.",
        bindings=(
            SpeakerBinding(
                speaker_key="s1",
                subject_index=1,
                character_label="Luca",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="s2",
                subject_index=2,
                character_label="Alberto",
                picture_slot_indexes=(2,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="s1", text="You are impossible."),
            DialogueTurn(order=2, speaker_key="s2", text="And you are still here."),
        ),
    )


def _silent_spec() -> ClipSpec:
    return ClipSpec(
        purpose="observe",
        story_intent="Luca watches the horizon.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium shot",
        actions="Luca stands silently at the edge of the rooftop.",
        audio="Harbor water and gentle breeze.",
        ending_state="Luca remains still, gazing into the distance.",
        bindings=(
            SpeakerBinding(
                speaker_key="s1",
                subject_index=1,
                character_label="Luca",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=(),
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="Goal",
        conflict="Conflict",
        required_change="Change",
        valid_speakers=("s1", "s2"),
        production_constraints={
            "speaker_bindings": [
                SpeakerBinding(
                    speaker_key="s1", subject_index=1, character_label="Luca", audio_slot_index=1
                ).model_dump(mode="json"),
                SpeakerBinding(
                    speaker_key="s2", subject_index=2, character_label="Alberto", audio_slot_index=2
                ).model_dump(mode="json"),
            ]
        },
    )


def _proposal(**updates: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "A notices the cost of the choice.",
        "story_intent": "Let the hesitation change the relationship.",
        "style": "Naturalistic coastal light.",
        "continuity": "Keep the table and window geometry unchanged.",
        "camera": "a medium two-shot",
        "actions": "A pauses with one hand on the notebook.",
        "audio": "Room tone and distant water.",
        "ending_state": "The choice remains unresolved.",
        "dialogue_mode": "NO_DIALOGUE",
    }
    values.update(updates)
    return LLMClipProposal.model_validate(values)


def test_single_speaker_timeline_materialization_and_silent_tail() -> None:
    spec = _single_speaker_spec()
    tags = {"s1": "<Audio 1>"}
    result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags=tags,
        effective_new_footage_sec=5.17,
        speech_requirement="REQUIRED",
    )
    detailed = result.sections["detailed_description"]
    assert "Execution timeline:" in detailed
    assert "0.00s-" in detailed
    assert "<d>[English] Twice. Twice? Probably.</d>" in detailed
    assert "mouth closes completely" in detailed
    assert "NO additional intelligible dialogue occurs" in detailed
    assert "Twice. Twice? Probably." not in detailed.replace("<d>[English] Twice. Twice? Probably.</d>", "")


def test_multi_speaker_timeline_handoff_and_listener_rules() -> None:
    spec = _multi_speaker_spec()
    tags = {"s1": "<Audio 1>", "s2": "<Audio 2>"}
    result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags=tags,
        effective_new_footage_sec=5.17,
        speech_requirement="REQUIRED",
    )
    detailed = result.sections["detailed_description"]
    assert "Execution timeline:" in detailed
    assert "SPEAKER_HANDOFF" in [ev.event_type for ev in materialize_target_timeline(spec).events]
    assert "keeps their lips fully closed" in detailed
    assert "the previous speaker's mouth closes" in detailed


def test_silent_spec_has_physical_action_timeline() -> None:
    spec = _silent_spec()
    result = project_h3_execution_prompt(
        spec,
        effective_new_footage_sec=5.17,
        speech_requirement="FORBIDDEN",
    )
    detailed = result.sections["detailed_description"]
    assert "Execution timeline:" in detailed
    assert "naturally closed lips" in detailed
    assert "<d>" not in detailed


def test_camera_intent_preserved_without_scene_director_plan() -> None:
    proposal = _proposal(
        shot_intent={
            "shot_purpose": "TIGHTEN_EMOTION",
            "shot_size": "MEDIUM",
            "camera_angle": "EYE_LEVEL",
            "start_framing": "a medium two-shot",
            "end_framing": "a tighter two-shot",
            "camera_movement": "DOLLY_IN",
            "movement_speed": "SLOW", "movement_target": "Lucas expression",
        },
        scene_director_plan=None,
    )
    spec = compile_llm_proposal(proposal, _packet())
    assert spec.shot_intent is not None
    assert spec.shot_intent.camera_movement == "DOLLY_IN"


def test_internal_metadata_filtered_from_prompt() -> None:
    spec = _single_speaker_spec()
    tags = {"s1": "<Audio 1>"}
    dirty_authority = {
        "location": "harbor rooftop",
        "lighting": "golden hour",
        "character_states": {"s1": {"pose": "standing"}},
        "evidence": {"source_candidate_id": "cand-123", "rendered_video_sha256": "abc"},
        "transition_authorized": False,
    }
    result = project_h3_execution_prompt(
        spec,
        speaker_audio_tags=tags,
        environment_authority=dirty_authority,
        effective_new_footage_sec=5.17,
    )
    text = result.text
    assert "character_states" not in text
    assert "source_candidate_id" not in text
    assert "transition_authorized" not in text
    assert "location: harbor rooftop" in text
    assert "lighting: golden hour" in text


def test_metadata_leak_audit_blocks() -> None:
    spec = _single_speaker_spec()
    tags = {"s1": "<Audio 1>"}
    result = project_h3_execution_prompt(spec, speaker_audio_tags=tags)

    fake_result = result.model_copy(
        update={"text": result.text + "\ninternal: evidence={'source_candidate_id': 'xyz'}"}
    )
    audit = build_h3_prompt_contract_audit(spec, fake_result, speaker_audio_tags=tags)
    assert "MODEL_FACING_INTERNAL_METADATA_LEAK" in audit.blocking_violations


def test_macro_speech_leak_audit_blocks() -> None:
    spec = _single_speaker_spec()
    tags = {"s1": "<Audio 1>"}
    result = project_h3_execution_prompt(spec, speaker_audio_tags=tags)

    fake_result = result.model_copy(
        update={"text": result.text + "\nLuca speaks continuously without pause."}
    )
    audit = build_h3_prompt_contract_audit(spec, fake_result, speaker_audio_tags=tags)
    assert "CURRENT_SEGMENT_OPEN_ENDED_SPEECH_LEAK" in audit.blocking_violations
