from __future__ import annotations

from h3_studio.db.models import Act, Beat, Episode, Project, Scene
from h3_studio.planning.quality_gate import validate_clip_quality
from h3_studio.planning.schemas import ClipSpec, PlannedEndingState, StoryPacket
from h3_studio.production.contract import evaluate_production_contract, text_sha256
from h3_studio.story.runtime_budget import build_episode_runtime_budget, simulate_episode_pacing


def _spec(*, purpose: str = "Character A takes the next step") -> ClipSpec:
    return ClipSpec(
        purpose=purpose,
        story_intent="Character A chooses to continue despite hesitation.",
        style="Stylized 3D, late golden-hour afternoon.",
        continuity="One continuous moment in the harbor.",
        camera="A stable medium tracking shot.",
        actions="Character A grips the satchel and takes one deliberate step.",
        audio="Harbor water and a soft sea breeze.",
        ending_state="Character A is moving toward town.",
        beat_events_advanced=("takes the next step",),
        planned_ending_state=PlannedEndingState(
            description="Character A is moving toward town.",
            character_states={"subject_a": {"motion_state": "walking"}},
            environment_state={
                "location": "harbor",
                "time_of_day": "late golden hour",
                "lighting_phase": "golden hour",
            },
            camera_state={"framing": "medium"},
            story_state={"completed_events": ["takes the next step"]},
            speaker_boundary={"first_speaker": None, "last_speaker": None},
        ),
        bindings=({
            "speaker_key": "speaker_a",
            "subject_index": 1,
            "character_label": "Character A",
            "audio_slot_index": 1,
        },),
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode A",
        act_title="Act A",
        scene_title="Scene A",
        beat_title="Beat A",
        current_act={"id": "act-a"},
        current_scene={"id": "scene-a"},
        current_beat={
            "id": "beat-a",
            "required_events": ["takes the next step"],
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
        },
        goal="Advance the beat",
        conflict="Hesitation",
        required_change="Character A moves forward",
        current_temporal_authority={
            "time_of_day": "late golden hour",
            "lighting_phase": "golden hour",
        },
        valid_speakers=("speaker_a",),
        clip_planning_envelope={"temporal_transition_authorized": False},
        beat_execution_plan={
            "accepted_clip_count": 0,
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
            "required_events_remaining": ["takes the next step"],
        },
    )


def test_production_contract_requires_scope_and_prompt_parity() -> None:
    prompt = "CURRENT TEMPORAL STATE: late golden-hour afternoon."
    snapshot = evaluate_production_contract(
        scope={"project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s", "beat_id": "b", "workflow_role": "START"},
        story_authority={"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        pacing_authority={"status": "PASS"},
        runtime_budget={
            "status": "PASS",
            "runtime_geometry": {
                "effective_new_duration_sec": 5.0,
                "fps": 24,
                "output_frames": 120,
            },
        },
        previous_canonical_authority={},
        actual_ending_authority={},
        environment_authority={"current_temporal_state": {"time_of_day": "late golden hour"}},
        reference_authority={"valid": True},
        speaker_voice_authority={},
        speech_contract={"mode": "SILENT"},
        clip_spec={
            "purpose": "A concrete purpose",
            "dialogue_turns": [],
            "intentional_vocal_events": [],
            "planned_ending_state": {"description": "complete"},
        },
        prompt_master={"sha256": text_sha256(prompt)},
        runtime_workflow={"prompt_sha256": text_sha256(prompt)},
        final_prompt=prompt,
        output_authority={"candidate_namespace": "candidates/1", "latent_namespace": "latents/1"},
    )
    assert snapshot.ready_to_render
    assert snapshot.checks[0].status != "BLOCK"


def test_contract_blocks_generic_purpose() -> None:
    prompt = "stable current state"
    snapshot = evaluate_production_contract(
        scope={"project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s", "beat_id": "b", "workflow_role": "START"},
        story_authority={"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        pacing_authority={"status": "PASS"}, runtime_budget={"status": "PASS"},
        previous_canonical_authority={}, actual_ending_authority={},
        environment_authority={"current_temporal_state": {"time_of_day": "golden hour"}},
        reference_authority={"valid": True}, speaker_voice_authority={},
        speech_contract={"mode": "SILENT"},
        clip_spec={"purpose": "ClipSpec", "dialogue_turns": [], "intentional_vocal_events": []},
        prompt_master={"sha256": text_sha256(prompt)}, runtime_workflow={"prompt_sha256": text_sha256(prompt)},
        final_prompt=prompt, output_authority={"candidate_namespace": "candidates/1"},
    )
    assert not snapshot.ready_to_render
    assert "GENERIC_OR_MISSING_CLIP_PURPOSE" in {item.reason for item in snapshot.checks}


def test_contract_blocks_future_temporal_phases_in_execution_prompt() -> None:
    prompt = "CURRENT TEMPORAL STATE: late golden-hour afternoon. Moonlit night is not part of this shot."
    snapshot = evaluate_production_contract(
        scope={"project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s", "beat_id": "b", "workflow_role": "START"},
        story_authority={"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        pacing_authority={"status": "PASS"}, runtime_budget={"status": "PASS"},
        previous_canonical_authority={}, actual_ending_authority={},
        environment_authority={
            "current_temporal_state": {"time_of_day": "late golden hour", "lighting_phase": "golden hour"},
            "transition_authorized": False,
        },
        reference_authority={"valid": True}, speaker_voice_authority={},
        speech_contract={"mode": "SILENT"},
        clip_spec={"purpose": "A concrete purpose", "dialogue_turns": [], "intentional_vocal_events": []},
        prompt_master={"sha256": text_sha256(prompt)}, runtime_workflow={"prompt_sha256": text_sha256(prompt)},
        final_prompt=prompt, output_authority={"candidate_namespace": "candidates/1"},
    )
    assert not snapshot.ready_to_render
    assert any(item.reason == "FUTURE_TEMPORAL_CONTEXT_LEAK" for item in snapshot.checks)


def test_contract_blocks_continue_without_canonical_ending_evidence() -> None:
    prompt = "CURRENT TEMPORAL STATE: late golden-hour afternoon."
    snapshot = evaluate_production_contract(
        scope={"project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s", "beat_id": "b", "workflow_role": "CONTINUE"},
        story_authority={"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        pacing_authority={"status": "PASS"}, runtime_budget={"status": "PASS"},
        previous_canonical_authority={}, actual_ending_authority={},
        environment_authority={"current_temporal_state": {"time_of_day": "late golden hour"}},
        reference_authority={"valid": True}, speaker_voice_authority={},
        speech_contract={"mode": "SILENT"},
        clip_spec={"purpose": "A concrete purpose", "dialogue_turns": [], "intentional_vocal_events": []},
        prompt_master={"sha256": text_sha256(prompt)}, runtime_workflow={"prompt_sha256": text_sha256(prompt)},
        final_prompt=prompt, output_authority={"candidate_namespace": "candidates/2"},
    )
    assert not snapshot.ready_to_render
    assert any(item.reason == "CANONICAL_LATENT_PROVENANCE_MISMATCH" for item in snapshot.checks)


def test_contract_blocks_story_scope_mismatch() -> None:
    prompt = "CURRENT TEMPORAL STATE: late golden-hour afternoon."
    snapshot = evaluate_production_contract(
        scope={"project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "wrong", "beat_id": "b", "workflow_role": "START"},
        story_authority={"valid": True, "act_id": "a", "scene_id": "s", "beat_id": "b"},
        pacing_authority={"status": "PASS"}, runtime_budget={"status": "PASS"},
        previous_canonical_authority={}, actual_ending_authority={},
        environment_authority={"current_temporal_state": {"time_of_day": "late golden hour"}},
        reference_authority={"valid": True}, speaker_voice_authority={},
        speech_contract={"mode": "SILENT"},
        clip_spec={"purpose": "A concrete purpose", "dialogue_turns": [], "intentional_vocal_events": []},
        prompt_master={"sha256": text_sha256(prompt)}, runtime_workflow={"prompt_sha256": text_sha256(prompt)},
        final_prompt=prompt, output_authority={"candidate_namespace": "candidates/1"},
    )
    assert not snapshot.ready_to_render
    assert any(item.reason == "SCOPE_AUTHORITY_MISMATCH" for item in snapshot.checks)


def test_runtime_budget_selects_nearest_geometry() -> None:
    budget = build_episode_runtime_budget(
        target_runtime_sec=660,
        accepted_effective_runtime_sec=0,
        start_effective_duration_sec=5.166666,
        continuation_effective_duration_sec=4.25,
        authored_target_clip_count=161,
    )
    assert budget.nearest_clip_count == 155
    assert budget.projected_final_runtime_sec == 659.666666
    assert budget.status == "ON_PACE"


def test_full_episode_simulation_preserves_authored_hierarchy() -> None:
    project = Project(name="P", slug="p")
    episode = Episode(project=project, episode_number=1, title="E", target_runtime_sec=120)
    act = Act(episode=episode, sequence_number=1, title="Act", target_runtime_sec=120)
    scene = Scene(act=act, sequence_number=1, title="Scene", target_runtime_sec=120, estimated_clip_budget=4)
    Beat(scene=scene, sequence_number=1, title="Beat", min_clip_budget=3, target_clip_budget=4, max_clip_budget=5)
    report = simulate_episode_pacing(
        episode,
        start_effective_duration_sec=5,
        continuation_effective_duration_sec=4,
    )
    assert report["budget_counts"] == {
        "scene_estimated_clip_total": 4,
        "beat_min_total": 3,
        "beat_target_total": 4,
        "beat_max_total": 5,
    }
    assert report["projected_runtime_range_sec"] == {
        "min": 13,
        "target_from_beats": 17,
        "target_from_authored_scenes": 17,
        "max": 21,
    }
    assert report["acts"][0]["scenes"][0]["beats"][0]["target_clips"] == 4


def test_quality_gate_keeps_current_temporal_authority() -> None:
    report = validate_clip_quality(_spec(), _packet())
    assert report.passed
