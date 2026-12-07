"""Tests for approving START (NEW_SCENE_REESTABLISH) candidates after a silent/FORBIDDEN clip."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from h3_studio.domain.enums import CandidateStatus, ClipStatus, WorkflowMode
from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
    prepare_candidate_approval,
)


def _dummy_session(mapping):
    class _Sess:
        def get(self, model, key):
            return mapping.get(key)
        def scalar(self, stmt):
            return None
    return _Sess()


def test_start_candidate_skips_continuation_source_restriction(tmp_path):
    vid = tmp_path / "c3.mp4"
    lat = tmp_path / "c3.safetensors"
    vid.write_bytes(b"v")
    lat.write_bytes(b"l")
    prev_id = uuid.uuid4()
    ep = SimpleNamespace(id=uuid.uuid4(), last_canonical_clip_id=prev_id)
    clip = SimpleNamespace(
        id=uuid.uuid4(),
        episode=ep,
        clip_index=3,
        previous_canonical_clip_id=prev_id,
        status=ClipStatus.REVIEW_PENDING,
        canonical_candidate_id=None,
    )
    cid_start = uuid.uuid4()
    cand_start = SimpleNamespace(
        id=cid_start,
        clip=clip,
        status=CandidateStatus.REVIEW_PENDING,
        video_path=str(vid),
        latent_path=str(lat),
        canonical_video_path=None,
        canonical_latent_path=None,
        artifact_set_json={},
        workflow_profile=SimpleNamespace(mode=WorkflowMode.START),
        workflow_snapshot_json={"metadata": {"workflow_mode": "START", "scene_transition_mode": "NEW_SCENE_REESTABLISH"}},
        production_contract_snapshot_json={"scope": {}},
    )
    plan = prepare_candidate_approval(_dummy_session({cid_start: cand_start}), cid_start)
    assert plan.clip_index == 3

    cid_cont = uuid.uuid4()
    cand_cont = SimpleNamespace(
        id=cid_cont,
        clip=clip,
        status=CandidateStatus.REVIEW_PENDING,
        video_path=str(vid),
        latent_path=str(lat),
        canonical_video_path=None,
        canonical_latent_path=None,
        artifact_set_json={},
        workflow_profile=SimpleNamespace(mode=WorkflowMode.CONTINUE),
        workflow_snapshot_json={"metadata": {"workflow_mode": "CONTINUE"}},
        production_contract_snapshot_json={"scope": {}},
    )
    try:
        prepare_candidate_approval(_dummy_session({cid_cont: cand_cont}), cid_cont)
    except CandidateApprovalError as exc:
        assert "invalid continuation source" in str(exc)
    else:
        raise AssertionError("Expected CONTINUE candidate without continuation source to fail approval")
