from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.workflows.converter import ui_workflow_to_api
from h3_studio.workflows.errors import WorkflowInjectionError
from h3_studio.workflows.injector import (
    ReferenceInjection,
    WorkflowInjectionRequest,
    WorkflowInjector,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry

TEMPLATE_ROOT = Path("/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom")


def test_ui_converter_uses_links_and_named_widgets() -> None:
    document = {
        "nodes": [
            {
                "id": 1,
                "type": "Primitive",
                "mode": 0,
                "inputs": [{"name": "value", "widget": {"name": "value"}}],
                "widgets_values_named": {"value": "hello", "frontend_only": "ignored"},
            },
            {
                "id": 2,
                "type": "Consumer",
                "mode": 0,
                "inputs": [{"name": "source", "link": 10}],
                "widgets_values_named": {},
            },
            {"id": 3, "type": "Disabled", "mode": 2, "inputs": []},
        ],
        "links": [[10, 1, 0, 2, 0, "STRING"]],
    }

    result = ui_workflow_to_api(document)

    assert result == {
        "1": {"class_type": "Primitive", "inputs": {"value": "hello"}},
        "2": {"class_type": "Consumer", "inputs": {"source": ["1", 0]}},
    }


def test_ui_converter_omits_dependency_on_disabled_optional_node() -> None:
    document = {
        "nodes": [
            {"id": 1, "type": "Disabled", "mode": 2, "inputs": []},
            {
                "id": 2,
                "type": "Consumer",
                "mode": 0,
                "inputs": [{"name": "source", "link": 10}],
                "widgets_values_named": {},
            },
        ],
        "links": [[10, 1, 0, 2, 0, "ANY"]],
    }

    assert ui_workflow_to_api(document)["2"]["inputs"] == {}


def _injector() -> WorkflowInjector:
    if not TEMPLATE_ROOT.exists():
        pytest.skip("local H3 workflow root is unavailable")
    return WorkflowInjector(WorkflowTemplateLoader(TEMPLATE_ROOT), ManifestRegistry.load_builtin())


def _reference(kind: ReferenceSlotKind = ReferenceSlotKind.PICTURE) -> ReferenceInjection:
    return ReferenceInjection(slot_kind=kind, slot_index=1, input_path="project/subject_v1.png")


def test_start_injects_prompt_seed_outputs_and_references() -> None:
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="generic subject-lock prompt",
            seed=42,
            output_prefix="projects/demo/video/clip_001/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
        )
    )

    assert result.prompt["138"]["inputs"]["value"] == "generic subject-lock prompt"
    assert result.prompt["129"]["inputs"]["noise_seed"] == 42
    assert result.prompt["92"]["inputs"]["filename_prefix"].endswith("candidate_001")
    assert result.prompt["167"]["inputs"]["clip_index"] == 1
    assert result.prompt["136"]["inputs"]["ref_images.ref_image_0"] == ["169", 0]
    assert "170" not in result.prompt
    assert result.metadata["workflow_mode"] == "START"
    assert result.metadata["output_nodes"] == {
        "video": "92",
        "latent": "167",
    }


def test_ref_image_size_is_injected_from_the_typed_semantic_control() -> None:
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="identity reference size validation",
            seed=43,
            output_prefix="projects/demo/video/clip_001/candidate_002",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
            ref_image_size="max",
        )
    )

    assert result.prompt["136"]["inputs"]["ref_image_size"] == "max"
    assert result.metadata["ref_image_size"] == "max"
    assert result.metadata["manifest_version"] == 1


def test_start_compacts_sparse_audio_identity_slot_for_h3() -> None:
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="Alberto speaks with the locked second voice reference",
            seed=43,
            output_prefix="projects/demo/video/clip_001/candidate_002",
            latent_prefix="projects/demo/latent/clip",
            references=(
                _reference(),
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.AUDIO,
                    slot_index=2,
                    input_path="voices/alberto_reference.mp4",
                ),
            ),
        )
    )

    h3_inputs = result.prompt["136"]["inputs"]
    assert h3_inputs["ref_audios.ref_audio_0"] == ["185", 0]
    assert "ref_audios.ref_audio_1" not in h3_inputs
    assert result.metadata["references"][1]["slot"] == 2
    assert result.metadata["references"][1]["effective_slot"] == 1


@pytest.mark.parametrize(
    ("profile", "audio_context"),
    [("h3_continue_voicelock_22_22", 22), ("h3_continue_voicelock_22_5", 5)],
)
def test_continue_loads_exact_canonical_n_minus_one(
    tmp_path: Path, profile: str, audio_context: int
) -> None:
    canonical = tmp_path / "clip_002_candidate_002.safetensors"
    canonical.touch()
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key=profile,
            clip_index=3,
            previous_clip_index=2,
            previous_canonical_latent=canonical,
            prompt="continue from the approved ending",
            seed=99,
            output_prefix="projects/demo/video/clip_003/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
        )
    )

    assert result.prompt["167"]["inputs"]["latent_path"] == str(canonical)
    assert result.prompt["167"]["inputs"]["clip_index"] == 2
    assert result.prompt["170"]["inputs"]["clip_index"] == 3
    assert result.prompt["168"]["inputs"]["context_length"] == "22"
    assert result.prompt["194"]["inputs"]["value"] == audio_context
    assert result.metadata["video_context"] == 22
    assert result.metadata["audio_context"] == audio_context
    assert result.metadata["output_nodes"] == {
        "video": "92",
        "latent": "170",
    }


def test_continue_rejects_noncanonical_index_and_missing_file(tmp_path: Path) -> None:
    request = WorkflowInjectionRequest(
        profile_key="h3_continue_voicelock_22_22",
        clip_index=3,
        previous_clip_index=1,
        previous_canonical_latent=tmp_path / "rejected_candidate.safetensors",
        prompt="continue",
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=(_reference(),),
    )

    with pytest.raises(WorkflowInjectionError, match="exactly clip N-1"):
        _injector().build(request)


def test_silent_video_only_context_never_wires_latent_even_if_provided(tmp_path: Path) -> None:
    """F15-G Audio Authority: SILENT_VIDEO_ONLY_CONTEXT must never wire the
    previous combined AV latent, even if the caller happens to also pass
    previous_canonical_latent (domain/invariants.py's ContinuationSourceRequirements
    only proves the latent isn't REQUIRED for this profile -- this proves the
    injector never CONSUMES one either, the actual non-negotiable safety
    guarantee: not-required != forbidden-to-consume, and this profile forbids
    it outright regardless of what the request object happens to carry)."""
    previous_video = tmp_path / "clip_002_candidate_002.mp4"
    previous_video.write_bytes(b"fake mp4 bytes for graph wiring test")
    previous_latent = tmp_path / "clip_002_candidate_002.safetensors"
    previous_latent.touch()

    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_continue_voicelock_22_22",
            clip_index=3,
            previous_clip_index=2,
            previous_canonical_latent=previous_latent,
            previous_canonical_video=previous_video,
            silent_context_profile="SILENT_VIDEO_ONLY_CONTEXT",
            prompt="silent continuation from approved video only",
            seed=101,
            output_prefix="projects/demo/video/clip_003/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
        )
    )

    # The load_latent node (167) is removed entirely by apply_video_only_context.
    assert "167" not in result.prompt
    # No node anywhere in the final graph references the latent file path.
    assert not any(
        str(previous_latent) in str(node.get("inputs", {}))
        for node in result.prompt.values()
    )
    # context_latent/context_audio inputs are absent from motion_context.
    motion_inputs = result.prompt["168"]["inputs"]
    assert "context_latent" not in motion_inputs
    assert "context_audio" not in motion_inputs
    # context_frames instead resolves from the approved previous video.
    assert "context_frames" in motion_inputs


def test_audio_only_reference_is_rejected() -> None:
    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=1,
        prompt="dialogue",
        seed=1,
        output_prefix="video/candidate",
        latent_prefix="latent/clip",
        references=(_reference(ReferenceSlotKind.AUDIO),),
    )

    with pytest.raises(WorkflowInjectionError, match="audio-only"):
        _injector().build(request)


def test_video_reference_uses_declared_component_adapter() -> None:
    video = ReferenceInjection(
        slot_kind=ReferenceSlotKind.VIDEO,
        slot_index=2,
        input_path="project/motion_v2.mp4",
    )
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="motion reference",
            seed=7,
            output_prefix="video/candidate",
            latent_prefix="latent/clip",
            references=(video,),
        )
    )

    assert result.prompt["180"]["inputs"] == {"file": "project/motion_v2.mp4"}
    assert result.prompt["181"]["inputs"] == {"video": ["180", 0]}
    # H3 resolves <Video N> by compact populated order, not the raw stable
    # slot number: the only populated video reference compacts to index 0
    # even though its stable slot_index is 2.
    assert result.prompt["136"]["inputs"]["ref_videos.ref_video_0"] == ["181", 0]
    assert "ref_videos.ref_video_1" not in result.prompt["136"]["inputs"]


def test_start_compacts_sparse_picture_identity_slot_for_h3() -> None:
    """Same compaction rule as audio (see the sparse-audio test above), now
    also enforced for PICTURE/VIDEO references -- a non-contiguous picture
    slot set (e.g. only the second preset member is present) must compact to
    a dense 0..N-1 index, matching the <Picture N> label the prompt bakes in.
    """

    first = ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, input_path="project/luca.png"
    )
    second = ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE, slot_index=3, input_path="project/alberto.png"
    )
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="two subjects, non-contiguous preset slots",
            seed=44,
            output_prefix="projects/demo/video/clip_001/candidate_003",
            latent_prefix="projects/demo/latent/clip",
            references=(first, second),
        )
    )

    h3_inputs = result.prompt["136"]["inputs"]
    assert h3_inputs["ref_images.ref_image_0"][0] != h3_inputs["ref_images.ref_image_1"][0]
    assert "ref_images.ref_image_2" not in h3_inputs
    metadata_by_slot = {item["slot"]: item["effective_slot"] for item in result.metadata["references"]}
    assert metadata_by_slot == {1: 1, 3: 2}


def test_picture_and_audio_slots_compact_independently() -> None:
    picture = ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE, slot_index=3, input_path="project/alberto.png"
    )
    audio = ReferenceInjection(
        slot_kind=ReferenceSlotKind.AUDIO,
        slot_index=2,
        input_path="voices/alberto_reference.mp4",
    )
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="Alberto alone, speaking",
            seed=45,
            output_prefix="projects/demo/video/clip_001/candidate_004",
            latent_prefix="projects/demo/latent/clip",
            references=(picture, audio),
        )
    )

    h3_inputs = result.prompt["136"]["inputs"]
    assert "ref_images.ref_image_0" in h3_inputs
    assert "ref_audios.ref_audio_0" in h3_inputs
    assert "ref_images.ref_image_1" not in h3_inputs
    assert "ref_audios.ref_audio_1" not in h3_inputs


def test_build_records_comfyui_effective_input_parity_evidence() -> None:
    result = _injector().build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="generic subject-lock prompt",
            seed=42,
            output_prefix="projects/demo/video/clip_001/candidate_001",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
        )
    )
    evidence = result.metadata["comfyui_effective_input"]
    assert evidence["match"] is True
    assert evidence["reference_count"] == 1
    import hashlib

    assert evidence["prompt_text_sha256"] == hashlib.sha256(
        b"generic subject-lock prompt"
    ).hexdigest()


def test_verify_effective_input_rejects_a_tampered_graph() -> None:
    from h3_studio.workflows.injector import WorkflowInjector

    injector = _injector()
    result = injector.build(
        WorkflowInjectionRequest(
            profile_key="h3_start_voicelock",
            clip_index=1,
            prompt="generic subject-lock prompt",
            seed=42,
            output_prefix="projects/demo/video/clip_001/candidate_002",
            latent_prefix="projects/demo/latent/clip",
            references=(_reference(),),
        )
    )
    manifest = injector.registry.get("h3_start_voicelock")
    tampered = dict(result.prompt)
    prompt_node_id = str(manifest.nodes["prompt"].node_id)
    tampered[prompt_node_id] = {
        **tampered[prompt_node_id],
        "inputs": {**tampered[prompt_node_id]["inputs"], "value": "a different prompt entirely"},
    }
    request = WorkflowInjectionRequest(
        profile_key="h3_start_voicelock",
        clip_index=1,
        prompt="generic subject-lock prompt",
        seed=42,
        output_prefix="projects/demo/video/clip_001/candidate_002",
        latent_prefix="projects/demo/latent/clip",
        references=(_reference(),),
    )
    with pytest.raises(WorkflowInjectionError, match="COMFYUI_PROMPT_PARITY_FAILED"):
        WorkflowInjector._verify_effective_input(tampered, manifest, request)


def test_unsafe_reference_path_is_rejected() -> None:
    with pytest.raises(ValidationError, match="safe and relative"):
        ReferenceInjection(
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
            input_path="../secret.png",
        )
