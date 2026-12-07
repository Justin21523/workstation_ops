"""P11: the official Studio code path accepts the P10 production templates.

CPU-only. P10 templates are copied into a tmp template root (the protected
Studio template root is never touched). Missing P10 files FAIL the test --
they must never be reported as a skipped/passing integration.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from h3_studio.domain.enums import (
    ReferenceSlotKind,
    RetryAction,
    SceneTransitionMode,
)
from h3_studio.domain.invariants import DomainInvariantError, resolve_continuation_source
from h3_studio.production.workflow_selection import WorkflowRole, role_for_candidate
from h3_studio.workflows.errors import WorkflowInjectionError, WorkflowManifestError
from h3_studio.workflows.injector import (
    ReferenceInjection,
    WorkflowInjectionRequest,
    WorkflowInjector,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry, validate_manifest_against_workflow
from h3_studio.workflows.registry import WorkflowSetRegistry
from tests.test_invariants import make_chain

P10_WORKFLOWS = Path(
    os.environ.get(
        "H3_P10_WORKFLOW_DIR",
        "/mnt/c/ai_projects/ai_workstation_migration/phase_qwen38_agent_macro1_2026-10-08/"
        "results/stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/"
        "flash_next/p10/workflows",
    )
)
P10_SET = "h3_p10_longform_production"
P10_FILES = (
    "H3_LONGFORM_REF2VA_START_PRODUCTION.json",
    "H3_LONGFORM_REF2VA_CONTINUE_PRODUCTION.json",
    "H3_LONGFORM_REF2VA_SPEAKER_SWITCH_PRODUCTION.json",
)


@pytest.fixture()
def p10_root(tmp_path: Path) -> Path:
    missing = [name for name in P10_FILES if not (P10_WORKFLOWS / name).is_file()]
    assert not missing, f"BLOCKED: P10 production templates not found in {P10_WORKFLOWS}: {missing}"
    root = tmp_path / "p10_template_root"
    root.mkdir()
    for name in P10_FILES:
        shutil.copyfile(P10_WORKFLOWS / name, root / name)
    return root


@pytest.fixture()
def injector(p10_root: Path) -> WorkflowInjector:
    return WorkflowInjector(WorkflowTemplateLoader(p10_root), ManifestRegistry.load_builtin())


def _picture(index: int, name: str) -> ReferenceInjection:
    return ReferenceInjection(
        slot_kind=ReferenceSlotKind.PICTURE, slot_index=index, input_path=name
    )


def _audio(index: int, name: str) -> ReferenceInjection:
    return ReferenceInjection(slot_kind=ReferenceSlotKind.AUDIO, slot_index=index, input_path=name)


def _profile_for(role: WorkflowRole) -> str:
    return WorkflowSetRegistry.load_builtin().get(P10_SET).roles[role]


def test_p10_set_is_unvalidated_and_maps_all_roles() -> None:
    definition = WorkflowSetRegistry.load_builtin().get(P10_SET)
    assert definition.validation_state == "UNVALIDATED"
    assert definition.roles[WorkflowRole.START] == "h3_p10_start"
    assert definition.roles[WorkflowRole.CONTINUE] == "h3_p10_continue_22_22"
    assert definition.roles[WorkflowRole.SPEAKER_FIX] == "h3_p10_speaker_switch_22_5"


def test_all_p10_manifests_validate_against_production_templates(
    injector: WorkflowInjector,
) -> None:
    registry = ManifestRegistry.load_builtin()
    for key in ("h3_p10_start", "h3_p10_continue_22_22", "h3_p10_speaker_switch_22_5"):
        manifest = registry.get(key)
        assert manifest.template_sha256 is not None
        validate_manifest_against_workflow(
            manifest, injector.loader.load(manifest.template_filename)
        )


def test_template_sha_pin_rejects_a_modified_template(p10_root: Path) -> None:
    path = p10_root / P10_FILES[0]
    path.write_bytes(path.read_bytes() + b"\n")
    registry = ManifestRegistry.load_builtin()
    manifest = registry.get("h3_p10_start")
    with pytest.raises(WorkflowManifestError, match="sha256 mismatch"):
        validate_manifest_against_workflow(
            manifest, WorkflowTemplateLoader(p10_root).load(manifest.template_filename)
        )


def test_new_scene_start_at_clip_gt_1_selects_start_and_builds_prompt(
    injector: WorkflowInjector,
) -> None:
    role = role_for_candidate(
        clip_index=5, scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH
    )
    assert role is WorkflowRole.START
    result = injector.build(
        WorkflowInjectionRequest(
            profile_key=_profile_for(role),
            clip_index=5,
            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
            prompt="new scene re-establish",
            seed=7,
            output_prefix="p11/video/clip_005/candidate_001",
            latent_prefix="p11/latent/clip",
            references=(_picture(1, "luca.png"),),
        )
    )
    assert result.metadata["workflow_mode"] == "START"
    assert result.prompt["167"]["inputs"]["clip_index"] == 5
    assert result.prompt["129"]["inputs"]["noise_seed"] == 7
    assert result.prompt["138"]["inputs"]["value"] == "new scene re-establish"
    assert "170" not in result.prompt


def test_normal_continue_loads_approved_canonical_parent(
    session: Session, injector: WorkflowInjector, tmp_path: Path
) -> None:
    _, _, approved, clip3 = make_chain(session)
    source = resolve_continuation_source(session, clip3)
    assert source is approved
    canonical = tmp_path / "clip_002.safetensors"
    canonical.touch()
    role = role_for_candidate(
        clip_index=3, scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION
    )
    assert role is WorkflowRole.CONTINUE
    result = injector.build(
        WorkflowInjectionRequest(
            profile_key=_profile_for(role),
            clip_index=3,
            previous_clip_index=2,
            previous_canonical_latent=canonical,
            prompt="continue",
            seed=11,
            output_prefix="p11/video/clip_003/candidate_001",
            latent_prefix="p11/latent/clip",
            references=(_picture(1, "luca.png"), _picture(2, "alberto.png")),
        )
    )
    assert result.metadata["workflow_mode"] == "CONTINUE"
    assert result.prompt["167"]["inputs"]["latent_path"] == str(canonical)
    assert result.prompt["167"]["inputs"]["clip_index"] == 2
    assert result.prompt["170"]["inputs"]["clip_index"] == 3
    assert result.prompt["194"]["inputs"]["value"] == 22
    assert result.metadata["audio_context"] == 22


def test_speaker_fix_retry_selects_audio_context_5(
    injector: WorkflowInjector, tmp_path: Path
) -> None:
    role = role_for_candidate(
        clip_index=3,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        retry_action=RetryAction.SPEAKER_FIX_5CTX,
    )
    assert role is WorkflowRole.SPEAKER_FIX
    canonical = tmp_path / "clip_002.safetensors"
    canonical.touch()
    result = injector.build(
        WorkflowInjectionRequest(
            profile_key=_profile_for(role),
            clip_index=3,
            previous_clip_index=2,
            previous_canonical_latent=canonical,
            prompt="speaker switch",
            seed=12,
            output_prefix="p11/video/clip_003/candidate_002",
            latent_prefix="p11/latent/clip",
            references=(_picture(1, "luca.png"), _picture(2, "alberto.png")),
        )
    )
    assert result.prompt["194"]["inputs"]["value"] == 5
    assert result.metadata["audio_context"] == 5
    assert result.metadata["video_context"] == 22


def test_rejected_parent_is_never_the_continuation_source(session: Session) -> None:
    clip2, rejected, approved, clip3 = make_chain(session)
    assert resolve_continuation_source(session, clip3) is approved
    assert resolve_continuation_source(session, clip3) is not rejected
    clip2.canonical_candidate = None
    clip2.canonical_candidate_id = None
    session.flush()
    with pytest.raises(DomainInvariantError, match="no canonical candidate"):
        resolve_continuation_source(session, clip3)


def test_injector_rejects_non_n_minus_1_parent(
    injector: WorkflowInjector, tmp_path: Path
) -> None:
    with pytest.raises(WorkflowInjectionError, match="exactly clip N-1"):
        injector.build(
            WorkflowInjectionRequest(
                profile_key="h3_p10_continue_22_22",
                clip_index=3,
                previous_clip_index=1,
                previous_canonical_latent=tmp_path / "rejected.safetensors",
                prompt="x",
                seed=1,
                output_prefix="v/c",
                latent_prefix="l/c",
                references=(_picture(1, "luca.png"),),
            )
        )


def test_slot_numbers_come_from_reference_authority_not_position(
    injector: WorkflowInjector,
) -> None:
    """Identity follows the explicit slot index, not argument order."""
    refs = (
        _picture(2, "alberto.png"),
        _audio(2, "alberto_voice.mp4"),
        _picture(1, "luca.png"),
        _audio(1, "luca_voice.mp4"),
    )
    forward = injector.build(
        WorkflowInjectionRequest(
            profile_key="h3_p10_start", clip_index=1, prompt="p", seed=1,
            output_prefix="v/c", latent_prefix="l/c", references=refs,
        )
    )
    reverse = injector.build(
        WorkflowInjectionRequest(
            profile_key="h3_p10_start", clip_index=1, prompt="p", seed=1,
            output_prefix="v/c", latent_prefix="l/c", references=tuple(reversed(refs)),
        )
    )
    assert forward.prompt == reverse.prompt
    bound = {(r["kind"], r["effective_slot"]): r["path"] for r in forward.metadata["references"]}
    assert bound == {
        ("PICTURE", 1): "luca.png",
        ("PICTURE", 2): "alberto.png",
        ("AUDIO", 1): "luca_voice.mp4",
        ("AUDIO", 2): "alberto_voice.mp4",
    }
