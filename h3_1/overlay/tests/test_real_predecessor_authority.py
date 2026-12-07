"""Regression coverage for real-H3 continuation predecessor authority."""

from __future__ import annotations

import pytest
from test_p1_p11_real_qwen_zero_h3 import _build_case_inputs
from test_p1_p11_v3_readiness_matrix import QUALIFICATION_REGISTRY

from h3_studio.domain.enums import WorkflowMode, WorkflowRole
from h3_studio.qualification.authority import (
    RealPredecessorAuthority,
    SeedScopePolicy,
    validate_real_predecessor_authority,
)


def test_p9_declares_complete_real_predecessor_authority() -> None:
    case = QUALIFICATION_REGISTRY["P9"]
    authority = case.real_predecessor
    assert authority is not None
    assert authority.required is True
    assert authority.workflow_role is WorkflowRole.START
    assert authority.workflow_mode is WorkflowMode.START
    assert authority.dialogue_mode == "NO_DIALOGUE"
    assert authority.load_latent_count == 0
    assert authority.save_latent_count == 1
    assert authority.seed_policy is SeedScopePolicy.CASE_SEED_SET_SCOPED_PER_CLIP
    assert authority.primary_seed == 91009
    assert authority.reserve_seeds == (91109, 91209)
    assert authority.camera_authority != authority.target_camera_authority


def test_missing_predecessor_authority_fails_closed() -> None:
    with pytest.raises(ValueError, match="requires real predecessor authority"):
        validate_real_predecessor_authority(
            None,
            case_id="P9",
            target_primary_seed=91009,
            target_reserve_seeds=(91109, 91209),
        )


def test_missing_seed_policy_fails_closed() -> None:
    with pytest.raises(ValueError):
        RealPredecessorAuthority(
            scene_relationship="SAME_SCENE_CONTINUATION",
            character_pattern="A / Zara",
            dialogue_mode="NO_DIALOGUE",
            camera_authority="baseline",
            target_camera_authority="reverse",
            ending_requirement="silent and stable",
            primary_seed=91009,
            reserve_seeds=(91109, 91209),
            seed_policy=None,  # type: ignore[arg-type]
        )


def test_seed_set_is_scoped_per_clip() -> None:
    authority = QUALIFICATION_REGISTRY["P9"].real_predecessor
    assert authority is not None
    resolved = validate_real_predecessor_authority(
        authority,
        case_id="P9",
        target_primary_seed=91009,
        target_reserve_seeds=(91109, 91209),
    )
    assert resolved.primary_seed == 91009
    # The same numeric seed is valid independently for predecessor and target.
    assert resolved.primary_seed == QUALIFICATION_REGISTRY["P9"].real_predecessor.primary_seed


def test_synthetic_predecessor_remains_ineligible_for_real_continuation(session) -> None:
    clip, _spec, _packet, _refs, _profile = _build_case_inputs("P9", session)
    predecessor = session.get(type(clip), clip.previous_canonical_clip_id)
    assert predecessor is not None and predecessor.canonical_candidate is not None
    metadata = predecessor.canonical_candidate.clip_spec_json or {}
    assert metadata["synthetic_zero_h3"] is True
    assert metadata["not_eligible_for_real_h3_continuation"] is True


def test_p9_target_registry_remains_continue_and_same_scene() -> None:
    case = QUALIFICATION_REGISTRY["P9"]
    assert case.expected_workflow_role is WorkflowRole.CONTINUE
    assert case.expected_workflow_mode is WorkflowMode.CONTINUE
    assert case.scene_transition_mode.value == "SAME_SCENE_NEW_SHOT"
    assert case.continuation_requirement == "SAME_SCENE_CONTINUATION"
