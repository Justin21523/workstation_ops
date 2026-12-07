from __future__ import annotations

from pathlib import Path

import pytest

from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.projection import _GraphReader, project_workflow

TEMPLATE_ROOT = Path("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom")


def _projection(profile_key: str):
    if not TEMPLATE_ROOT.exists():
        pytest.skip("local H3 workflow root is unavailable")
    manifests = ManifestRegistry.load_builtin()
    return project_workflow(
        manifests.get(profile_key),
        WorkflowTemplateLoader(TEMPLATE_ROOT),
    )


def _controls(projection) -> dict[str, object]:
    return {control.key: control for control in projection.controls}


def test_start_projects_golden_template_baseline() -> None:
    projection = _projection("h3_start_voicelock")
    controls = _controls(projection)

    assert projection.workflow_mode.value == "START"
    assert controls["resolution"].effective_value == "736x416"
    assert controls["clip_duration"].effective_value == 5
    assert controls["fps"].effective_value == 24
    assert controls["ref_image_size"].effective_value == "match"
    assert controls["turbo_enabled"].effective_value is False
    assert controls["full_steps"].effective_value == 20
    assert controls["turbo_steps"].effective_value == 4
    assert controls["sampler"].effective_value == "res_multistep"
    assert controls["scheduler"].effective_value == "simple"
    assert controls["denoise"].effective_value == 1
    assert controls["video_context"].effective_value is None
    assert controls["audio_context"].effective_value is None
    assert controls["video_context"].production_validation_state == "UNSUPPORTED"
    assert controls["latent_chain"].effective_value.startswith("START:")


def test_continue_projects_22_22_from_effective_graph_inputs() -> None:
    controls = _controls(_projection("h3_continue_voicelock_22_22"))

    assert controls["video_context"].effective_value == 22
    assert controls["audio_context"].effective_value == 22
    assert controls["video_context"].source == "TEMPLATE"
    assert controls["audio_context"].source == "TEMPLATE"
    assert controls["latent_chain"].effective_value == (
        "LOAD approved canonical N-1; SAVE current candidate N"
    )


def test_speaker_fix_projects_22_5_context() -> None:
    controls = _controls(_projection("h3_continue_voicelock_22_5"))

    assert controls["video_context"].effective_value == 22
    assert controls["audio_context"].effective_value == 5
    assert controls["audio_context"].editable is False


def test_linked_input_wins_over_stale_local_widget_value() -> None:
    if not TEMPLATE_ROOT.exists():
        pytest.skip("local H3 workflow root is unavailable")
    loaded = WorkflowTemplateLoader(TEMPLATE_ROOT).load(
        "H3_LONGFORM_REF2VA_02_CONTINUE_FULLREF_VOICELOCK_SPEAKER_SWITCH_5CTX_16GB.json"
    )
    loaded.node_index[168]["widgets_values_named"]["audio_context_length"] = 22

    reader = _GraphReader(loaded)
    resolved = reader.input(168, "audio_context_length")

    assert resolved is not None
    assert resolved.linked is True
    assert resolved.value == 5


def test_runtime_derived_values_never_copy_historical_template_values() -> None:
    controls = _controls(_projection("h3_continue_voicelock_22_5"))

    assert controls["seed"].effective_value is None
    assert controls["seed"].source == "RUNTIME_DERIVED"
    assert controls["output_prefix"].effective_value is None
    assert controls["output_prefix"].source == "RUNTIME_DERIVED"
    assert controls["latent_index"].effective_value is None
    assert controls["latent_index"].source == "RUNTIME_DERIVED"
    assert controls["seed"].editable is False
    assert controls["latent_index"].editable is False


def test_reference_capability_projection_keeps_paired_av_partial() -> None:
    projection = _projection("h3_start_voicelock")

    assert projection.reference_capabilities.picture_slots == 9
    assert projection.reference_capabilities.video_slots == 3
    assert projection.reference_capabilities.audio_slots == 3
    assert projection.reference_capabilities.paired_video_audio_slots == 0
    assert projection.reference_capabilities.paired_video_audio_state == "PARTIAL"


def test_override_only_supported_manifest_control() -> None:
    if not TEMPLATE_ROOT.exists():
        pytest.skip("local H3 workflow root is unavailable")
    manifests = ManifestRegistry.load_builtin()
    with pytest.raises(ValueError, match="not safely overrideable"):
        project_workflow(
            manifests.get("h3_start_voicelock"),
            WorkflowTemplateLoader(TEMPLATE_ROOT),
            candidate_overrides={"turbo_enabled": True},
        )


def test_effective_source_preserves_project_episode_candidate_precedence() -> None:
    if not TEMPLATE_ROOT.exists():
        pytest.skip("local H3 workflow root is unavailable")
    manifests = ManifestRegistry.load_builtin()
    loader = WorkflowTemplateLoader(TEMPLATE_ROOT)

    project = project_workflow(
        manifests.get("h3_continue_voicelock_22_22"),
        loader,
        project_overrides={"ref_image_size": "max"},
    )
    episode = project_workflow(
        manifests.get("h3_continue_voicelock_22_22"),
        loader,
        project_overrides={"ref_image_size": "max"},
        episode_overrides={"ref_image_size": "match"},
    )
    candidate = project_workflow(
        manifests.get("h3_continue_voicelock_22_22"),
        loader,
        project_overrides={"ref_image_size": "match"},
        episode_overrides={"ref_image_size": "match"},
        candidate_overrides={"ref_image_size": "max"},
    )

    assert _controls(project)["ref_image_size"].source == "PROJECT"
    assert _controls(episode)["ref_image_size"].source == "EPISODE"
    assert _controls(candidate)["ref_image_size"].source == "CANDIDATE"
