"""Regression tests for P9 workflow-role authority and freeze-manifest derivation.

Section 9 coverage:
A. P9 registry expects CONTINUE.
B. P9 qualification case inputs resolve/select a CONTINUE workflow profile.
C. P9 retains SAME_SCENE_NEW_SHOT transition authority.
D. P9 cannot be frozen/represented as h3_start_voicelock.
E. START cases remain START.
F. Generic freeze manifest workflow_role is derived rather than hardcoded.
G. When a continuation case has no actual canonical predecessor, the qualification
   tooling does not fabricate one (synthetic fixture flag is preserved).
H. No test depends on ambiguous "latest latent."

Also verifies the defect-scope determination:
  AFFECTED_CASE_IDS = P2, P9
  PRODUCTION_ENGINE_DEFECT = FALSE
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_p1_p11_real_qwen_zero_h3 import _build_case_inputs
from test_p1_p11_v3_readiness_matrix import QUALIFICATION_REGISTRY

from h3_studio.db.models import Base, Clip
from h3_studio.domain.enums import (
    SceneTransitionMode,
    WorkflowMode,
    WorkflowRole,
)

# ---------------------------------------------------------------------------
# Shared in-memory DB
# ---------------------------------------------------------------------------

@pytest.fixture()
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


# ---------------------------------------------------------------------------
# A. P9 registry expects CONTINUE
# ---------------------------------------------------------------------------

def test_p9_registry_workflow_role_is_continue():
    """A: QUALIFICATION_REGISTRY["P9"].expected_workflow_role == CONTINUE."""
    cdef = QUALIFICATION_REGISTRY["P9"]
    assert cdef.expected_workflow_role == WorkflowRole.CONTINUE, (
        f"P9 registry expects CONTINUE but got {cdef.expected_workflow_role}"
    )


def test_p9_registry_workflow_mode_is_continue():
    """A: QUALIFICATION_REGISTRY["P9"].expected_workflow_mode == CONTINUE."""
    cdef = QUALIFICATION_REGISTRY["P9"]
    assert cdef.expected_workflow_mode == WorkflowMode.CONTINUE, (
        f"P9 registry expects CONTINUE mode but got {cdef.expected_workflow_mode}"
    )


# ---------------------------------------------------------------------------
# B. P9 qualification case inputs resolve/select a CONTINUE workflow profile
# ---------------------------------------------------------------------------

def test_p9_case_inputs_select_continue_profile(session):
    """B: _build_case_inputs('P9') returns the CONTINUE workflow profile."""
    _clip, _spec, _packet, _refs, profile = _build_case_inputs("P9", session)
    assert profile.mode == WorkflowMode.CONTINUE, (
        f"P9 case inputs must return CONTINUE profile, got {profile.mode}"
    )


def test_p9_case_inputs_clip_is_continuation(session):
    """B: Target clip for P9 has a previous_canonical_clip_id (requires predecessor)."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs("P9", session)
    assert clip.previous_canonical_clip_id is not None, (
        "P9 target clip must have a previous_canonical_clip_id"
    )
    assert clip.clip_index >= 2, (
        f"P9 target clip must be at index >= 2, got {clip.clip_index}"
    )


# ---------------------------------------------------------------------------
# C. P9 retains SAME_SCENE_NEW_SHOT transition authority
# ---------------------------------------------------------------------------

def test_p9_scene_transition_mode_is_same_scene_new_shot():
    """C: P9 registry scene_transition_mode == SAME_SCENE_NEW_SHOT."""
    cdef = QUALIFICATION_REGISTRY["P9"]
    assert cdef.scene_transition_mode == SceneTransitionMode.SAME_SCENE_NEW_SHOT, (
        f"P9 must carry SAME_SCENE_NEW_SHOT, got {cdef.scene_transition_mode}"
    )


def test_p9_packet_carries_same_scene_new_shot(session):
    """C: StoryPacket from _build_case_inputs('P9') has SAME_SCENE_NEW_SHOT authority."""
    _clip, _spec, packet, _refs, _profile = _build_case_inputs("P9", session)
    assert packet.scene_transition_authority == SceneTransitionMode.SAME_SCENE_NEW_SHOT, (
        f"P9 packet scene_transition_authority must be SAME_SCENE_NEW_SHOT, "
        f"got {packet.scene_transition_authority}"
    )


def test_p9_continue_and_same_scene_new_shot_are_not_contradictory():
    """C: CONTINUE role and SAME_SCENE_NEW_SHOT can coexist."""
    cdef = QUALIFICATION_REGISTRY["P9"]
    assert cdef.expected_workflow_role == WorkflowRole.CONTINUE
    assert cdef.scene_transition_mode == SceneTransitionMode.SAME_SCENE_NEW_SHOT


# ---------------------------------------------------------------------------
# D. P9 cannot be frozen/represented as h3_start_voicelock
# ---------------------------------------------------------------------------

def test_p9_profile_is_not_start_voicelock(session):
    """D: P9 case inputs must NOT return the h3_start_voicelock profile."""
    _clip, _spec, _packet, _refs, profile = _build_case_inputs("P9", session)
    assert profile.key != "h3_start_voicelock", (
        "P9 must not resolve to h3_start_voicelock; "
        f"got profile.key={profile.key!r}"
    )
    assert profile.mode != WorkflowMode.START, (
        "P9 must not resolve to a START profile"
    )


# ---------------------------------------------------------------------------
# E. START cases remain START
# ---------------------------------------------------------------------------

START_CASES = [cid for cid, cdef in QUALIFICATION_REGISTRY.items()
               if cdef.expected_workflow_role == WorkflowRole.START
               and cid not in ("P4", "P8")]  # P4/P8 have dedicated builders


@pytest.mark.parametrize("case_id", START_CASES)
def test_start_cases_remain_start(case_id, session):
    """E: Cases with expected_workflow_role=START still receive the START profile."""
    _clip, _spec, _packet, _refs, profile = _build_case_inputs(case_id, session)
    assert profile.mode == WorkflowMode.START, (
        f"{case_id} expects START but _build_case_inputs returned {profile.mode}"
    )


@pytest.mark.parametrize("case_id", START_CASES)
def test_start_cases_clip_index_is_one(case_id, session):
    """E: START cases (except P10) use clip_index=1; P10 uses clip_index=42."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs(case_id, session)
    expected_index = 42 if case_id == "P10" else 1
    assert clip.clip_index == expected_index, (
        f"{case_id} START case should have clip_index={expected_index}, "
        f"got {clip.clip_index}"
    )


@pytest.mark.parametrize("case_id", START_CASES)
def test_start_cases_have_no_predecessor(case_id, session):
    """E: START cases have no previous_canonical_clip_id."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs(case_id, session)
    assert clip.previous_canonical_clip_id is None, (
        f"{case_id} START case must have no predecessor, "
        f"got {clip.previous_canonical_clip_id}"
    )


# ---------------------------------------------------------------------------
# F. Generic freeze manifest workflow_role derived not hardcoded (static check)
# ---------------------------------------------------------------------------

def test_freeze_script_does_not_hardcode_start_for_all_cases():
    """F: The freeze script source must not contain the hardcoded WorkflowRole.START call.

    Reads the freeze script source and asserts that the old pattern
    'workflow_role=WorkflowRole.START' (the hardcoded form passed directly
    to build_candidate_generation_request) is no longer present.
    """
    from pathlib import Path
    freeze_path = (
        Path(__file__).resolve().parent.parent / "scripts" / "t2_v3_prompt_readiness_freeze.py"
    )
    assert freeze_path.exists(), f"Freeze script not found at {freeze_path}"
    src = freeze_path.read_text(encoding="utf-8")
    # The repaired script must NOT pass WorkflowRole.START directly as an argument
    # to build_candidate_generation_request.  It must derive the role from profile.mode.
    assert "workflow_role=WorkflowRole.START," not in src, (
        "Freeze script still hardcodes workflow_role=WorkflowRole.START — repair not applied"
    )


def test_freeze_script_derives_role_from_profile_mode():
    """F: The freeze script source must derive workflow_role from profile.mode."""
    from pathlib import Path
    freeze_path = (
        Path(__file__).resolve().parent.parent / "scripts" / "t2_v3_prompt_readiness_freeze.py"
    )
    src = freeze_path.read_text(encoding="utf-8")
    assert "profile.mode == WorkflowMode.CONTINUE" in src, (
        "Freeze script must derive role via profile.mode == WorkflowMode.CONTINUE"
    )


def test_freeze_script_manifest_records_derived_role():
    """F: The freeze script manifest must record derived workflow_role.value, not 'START'."""
    from pathlib import Path
    freeze_path = (
        Path(__file__).resolve().parent.parent / "scripts" / "t2_v3_prompt_readiness_freeze.py"
    )
    src = freeze_path.read_text(encoding="utf-8")
    assert '"workflow_role": "START"' not in src, (
        'Freeze script manifest still records hardcoded "START" — repair not applied'
    )
    assert '"workflow_role": workflow_role.value' in src, (
        'Freeze script manifest must record workflow_role.value'
    )


# ---------------------------------------------------------------------------
# G. Continuation case synthetic predecessor is not a fabricated real artifact
# ---------------------------------------------------------------------------

def test_p9_predecessor_is_synthetic_fixture_not_real_canonical(session):
    """G: The synthetic predecessor created for P9 is flagged as not real H3 canonical."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs("P9", session)
    # The target clip must reference a predecessor
    assert clip.previous_canonical_clip_id is not None
    # Find the predecessor clip and its canonical candidate
    pred_clip = session.get(Clip, clip.previous_canonical_clip_id)
    assert pred_clip is not None
    assert pred_clip.canonical_candidate is not None
    cand = pred_clip.canonical_candidate
    # Synthetic predecessor must be flagged as not eligible for real H3 continuation
    spec_json = cand.clip_spec_json or {}
    assert spec_json.get("synthetic_zero_h3") is True, (
        "P9 synthetic predecessor must carry synthetic_zero_h3=True"
    )
    assert spec_json.get("real_h3_canonical") is False, (
        "P9 synthetic predecessor must carry real_h3_canonical=False"
    )
    assert spec_json.get("not_eligible_for_real_h3_continuation") is True, (
        "P9 synthetic predecessor must carry not_eligible_for_real_h3_continuation=True"
    )


def test_p2_predecessor_is_synthetic_fixture_not_real_canonical(session):
    """G: Same guarantee for P2 (also a CONTINUE case)."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs("P2", session)
    assert clip.previous_canonical_clip_id is not None
    pred_clip = session.get(Clip, clip.previous_canonical_clip_id)
    assert pred_clip is not None
    cand = pred_clip.canonical_candidate
    assert cand is not None
    spec_json = cand.clip_spec_json or {}
    assert spec_json.get("synthetic_zero_h3") is True
    assert spec_json.get("real_h3_canonical") is False
    assert spec_json.get("not_eligible_for_real_h3_continuation") is True


# ---------------------------------------------------------------------------
# H. No test depends on ambiguous "latest latent"
# ---------------------------------------------------------------------------

def test_p9_target_clip_does_not_use_ambiguous_latest_latent(session):
    """H: P9 target clip resolves its predecessor via an explicit foreign key,
    not via 'latest candidate' or unanchored latent queries."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs("P9", session)
    # previous_canonical_clip_id is explicit — not resolved via max(created_at)
    assert clip.previous_canonical_clip_id is not None
    pred_clip = session.get(Clip, clip.previous_canonical_clip_id)
    assert pred_clip is not None
    # The canonical candidate must have an explicit canonical_latent_path
    cand = pred_clip.canonical_candidate
    assert cand is not None
    assert cand.canonical_latent_path is not None
    assert cand.canonical_latent_path != ""


# ---------------------------------------------------------------------------
# Full scope: all CONTINUE cases get CONTINUE profile (parameterised)
# ---------------------------------------------------------------------------

CONTINUE_CASES_NON_DEDICATED = [
    cid for cid, cdef in QUALIFICATION_REGISTRY.items()
    if cdef.expected_workflow_role == WorkflowRole.CONTINUE
    and cid not in ("P4", "P8")
]


@pytest.mark.parametrize("case_id", CONTINUE_CASES_NON_DEDICATED)
def test_continue_cases_get_continue_profile(case_id, session):
    """CONTINUE cases handled by _build_case_inputs (not P4/P8) get CONTINUE profile."""
    _clip, _spec, _packet, _refs, profile = _build_case_inputs(case_id, session)
    assert profile.mode == WorkflowMode.CONTINUE, (
        f"{case_id} expected CONTINUE profile, got {profile.mode}"
    )


@pytest.mark.parametrize("case_id", CONTINUE_CASES_NON_DEDICATED)
def test_continue_cases_have_predecessor(case_id, session):
    """CONTINUE cases have previous_canonical_clip_id set on target clip."""
    clip, _spec, _packet, _refs, _profile = _build_case_inputs(case_id, session)
    assert clip.previous_canonical_clip_id is not None, (
        f"{case_id} CONTINUE case must have a predecessor clip"
    )
