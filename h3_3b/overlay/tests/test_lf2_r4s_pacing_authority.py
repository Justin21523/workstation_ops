from __future__ import annotations

from pathlib import Path

from h3_studio.db.models import Beat
from h3_studio.production.voice_authority import build_voice_authority_evidence
from h3_studio.story.pacing_authority import (
    beat_completion_allowed,
    build_beat_execution_plan,
    build_runtime_plan,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.projection import resolve_workflow_runtime_geometry


def test_minimum_budget_overrides_llm_and_stale_progress() -> None:
    beat = Beat(
        sequence_number=1,
        title="Beat",
        required_events_json=["event-a"],
        min_clip_budget=3,
        target_clip_budget=4,
        max_clip_budget=5,
        progress_json={"status": "COMPLETED", "exit_condition_met": True},
    )
    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=2,
        actual_events=["event-a"],
        actual_exit_condition_met=True,
    )
    # The minimum is a hard automatic-completion floor, even with explicit
    # actual evidence.
    assert not beat_completion_allowed(plan)
    assert "BEAT_UNDER_MIN_BUDGET" in plan.codes


def test_runtime_plan_uses_workflow_effective_duration() -> None:
    plan = build_runtime_plan(
        target_runtime_sec=660,
        accepted_effective_runtime_sec=8.5,
        start_effective_duration_sec=5.166666,
        continuation_effective_duration_sec=4.25,
        accepted_clip_count=2,
    )
    assert plan["planned_clip_count"] == 155
    assert plan["projected_final_runtime_sec"] == 659.666666
    assert plan["remaining_runtime_sec"] == 651.5


def test_stale_beat_progress_cannot_mark_under_minimum_plan_complete() -> None:
    beat_a = Beat(
        sequence_number=1,
        title="Beat A",
        required_events_json=["a", "b"],
        min_clip_budget=3,
        target_clip_budget=4,
        max_clip_budget=5,
        progress_json={"status": "COMPLETED", "exit_condition_met": True, "completed_events": ["a", "b"]},
    )
    plan = build_beat_execution_plan(
        beat_a,
        accepted_clip_count=2,
        actual_events=["a", "b"],
        actual_exit_condition_met=True,
    )
    assert plan.status == "UNDER_MIN"
    assert plan.exit_eligible is False


def test_generic_voice_authority_matches_audio_loader_paths() -> None:
    refs = [
        {
            "reference_id": "audio-a", "reference_version": 1, "checksum": "a" * 64,
            "slot_kind": "AUDIO", "slot_index": 1, "speaker_key": "speaker_a",
            "subject_key": "subject_a", "entity_key": "character_a", "is_primary_voice": True,
            "staging": {"staged_input_path": "h3_studio/audio_a.wav", "destination_checksum": "a" * 64},
        },
        {
            "reference_id": "audio-b", "reference_version": 2, "checksum": "b" * 64,
            "slot_kind": "AUDIO", "slot_index": 2, "speaker_key": "speaker_b",
            "subject_key": "subject_b", "entity_key": "character_b", "is_primary_voice": True,
            "staging": {"staged_input_path": "h3_studio/audio_b.wav", "destination_checksum": "b" * 64},
        },
    ]
    prompt = {
        "187": {"class_type": "LoadAudio", "inputs": {"audio": "h3_studio/audio_a.wav"}},
        "188": {"class_type": "LoadAudio", "inputs": {"audio": "h3_studio/audio_b.wav"}},
    }
    evidence = build_voice_authority_evidence(refs, prompt)
    assert evidence["valid"] is True
    assert [item["speaker_key"] for item in evidence["bindings"]] == ["speaker_a", "speaker_b"]


def test_voice_authority_blocks_api_path_mismatch() -> None:
    refs = [{
        "reference_id": "audio-a", "reference_version": 1, "checksum": "a" * 64,
        "slot_kind": "AUDIO", "slot_index": 1, "speaker_key": "speaker_a",
        "is_primary_voice": True,
        "staging": {"staged_input_path": "h3_studio/audio_a.wav", "destination_checksum": "a" * 64},
    }]
    evidence = build_voice_authority_evidence(
        refs,
        {"187": {"class_type": "LoadAudio", "inputs": {"audio": "wrong.wav"}}},
    )
    assert evidence["valid"] is False


def test_builtin_workflows_report_graph_derived_runtime_geometry() -> None:
    registry = ManifestRegistry.load_builtin()
    loader = WorkflowTemplateLoader(
        Path("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom")
    )
    start = resolve_workflow_runtime_geometry(registry.get("h3_start_voicelock"), loader)
    cont = resolve_workflow_runtime_geometry(
        registry.get("h3_continue_voicelock_22_22"), loader
    )
    assert start.fps == 24
    assert start.output_frames == 124
    assert cont.video_context_frames == 22
    assert cont.audio_context_frames == 22
    assert cont.effective_new_duration_sec < start.effective_new_duration_sec
