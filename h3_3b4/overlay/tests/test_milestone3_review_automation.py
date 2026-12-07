from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RenderJobStatus,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: FastAPI) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "m3-review.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_candidate_fixture(
    application: FastAPI,
    *,
    clip_index: int = 1,
    candidate_number: int = 1,
    candidate_status: CandidateStatus = CandidateStatus.REVIEW_PENDING,
    has_video: bool = True,
    is_failed_render: bool = False,
    is_canonical: bool = False,
    has_dialogue: bool = False,
) -> dict[str, uuid.UUID]:
    output_root = application.state.settings.resolved_comfyui_output_root
    video_relative = f"clips/c_{clip_index}_{candidate_number}.mp4"
    latent_relative = f"latents/c_{clip_index}_{candidate_number}.safetensors"

    if has_video:
        vpath = output_root / video_relative
        vpath.parent.mkdir(parents=True, exist_ok=True)
        vpath.write_bytes(b"test-video-content")

    with application.state.session_factory() as session:
        project = Project(name=f"Proj-{uuid.uuid4().hex[:6]}", slug=f"proj-{uuid.uuid4().hex[:6]}")
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode 1",
            target_runtime_sec=60,
            production_status=ProductionStatus.REVIEW_PENDING,
        )
        clip = Clip(
            episode=episode,
            clip_index=clip_index,
            status=ClipStatus.ACCEPTED if is_canonical else ClipStatus.REVIEW_PENDING,
            expected_ending_state_json={"location": "planned_harbor", "description": "Planned expectation"},
        )
        candidate = Candidate(
            clip=clip,
            candidate_number=candidate_number,
            status=candidate_status,
            seed=4242,
            video_path=video_relative if has_video else None,
            latent_path=latent_relative if has_video else None,
            clip_spec_json={
                "dialogue_turns": [{"speaker": "S1", "text": "Hello"}] if has_dialogue else [],
                "workflow_mode": "START" if clip_index == 1 else "CONTINUE",
            },
            qc_review_json={
                "candidate_quality_report": {
                    "components": {
                        "speech_adherence": {
                            "status": "PASS",
                            "classification": "NO_SPEECH" if not has_dialogue else "DIALOGUE_MATCH",
                        }
                    }
                }
            },
        )
        session.add(project)
        session.flush()
        if is_canonical:
            clip.canonical_candidate_id = candidate.id
            candidate.canonical_video_path = video_relative
            candidate.canonical_latent_path = latent_relative

        if is_failed_render:
            rjob = RenderJob(
                candidate=candidate,
                attempt_number=1,
                status=RenderJobStatus.FAILED,
                backend_key="comfyui",
                error_code="GPU_OOM",
                error_message="CUDA out of memory",
            )
            session.add(rjob)

        session.add(project)
        session.commit()
        return {
            "project_id": project.id,
            "episode_id": episode.id,
            "clip_id": clip.id,
            "candidate_id": candidate.id,
        }


def test_candidate_action_eligibility_review_pending(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.REVIEW_PENDING, has_video=True)

    resp = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/eligibility")
    assert resp.status_code == 200
    res = resp.json()

    # REVIEW_PENDING Candidate on clip 1 (START):
    assert res["approve"]["eligible"] is True
    assert res["reroll"]["eligible"] is True
    assert res["rewrite"]["eligible"] is True
    # Clip 1 START is ineligible for Speaker Fix (22/5)
    assert res["speaker_fix"]["eligible"] is False
    assert any("START clips" in r for r in res["speaker_fix"]["reasons"])
    # Not FAILED, so infrastructure retry is ineligible
    assert res["infrastructure_retry"]["eligible"] is False


def test_candidate_action_eligibility_speaker_fix_on_continue_clip(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    # Clip 2 (CONTINUE) with dialogue
    data = _seed_candidate_fixture(
        app,
        clip_index=2,
        candidate_status=CandidateStatus.REVIEW_PENDING,
        has_video=True,
        has_dialogue=True,
    )

    resp = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/eligibility")
    assert resp.status_code == 200
    res = resp.json()
    assert res["speaker_fix"]["eligible"] is True


def test_candidate_action_eligibility_failed_infrastructure(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(
        app,
        clip_index=1,
        candidate_status=CandidateStatus.FAILED,
        has_video=False,
        is_failed_render=True,
    )

    resp = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/eligibility")
    assert resp.status_code == 200
    res = resp.json()

    # FAILED candidate with only failed render jobs and no video is eligible for infra retry
    assert res["infrastructure_retry"]["eligible"] is True
    assert res["approve"]["eligible"] is False
    assert res["reroll"]["eligible"] is True


def test_candidate_action_eligibility_canonical_locked(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(
        app,
        clip_index=1,
        candidate_status=CandidateStatus.APPROVED,
        has_video=True,
        is_canonical=True,
    )

    resp = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/eligibility")
    assert resp.status_code == 200
    res = resp.json()

    # Canonical candidate cannot be approved, rerolled, or rewritten
    assert res["is_canonical"] is True
    assert res["approve"]["eligible"] is False
    assert res["reroll"]["eligible"] is False
    assert res["rewrite"]["eligible"] is False
    assert res["infrastructure_retry"]["eligible"] is False


def test_review_card_exposes_expected_and_actual_ending(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.REVIEW_PENDING, has_video=True)

    resp = client.get(f"/api/v1/review/candidates/{data['candidate_id']}/review-card")
    assert resp.status_code == 200
    card = resp.json()
    assert "clip" in card
    assert "expected_ending_state" in card["clip"]
    assert card["clip"]["expected_ending_state"]["location"] == "planned_harbor"


def test_approve_candidate_requires_ending_confirmation(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.REVIEW_PENDING, has_video=True)

    # Missing ending confirmation should fail with 422
    payload = {
        "checklist": {
            "character_identity_acceptable": True,
            "voice_identity_acceptable": True,
            "speaker_mouth_behavior_acceptable": True,
            "quality_no_critical_failure": True,
            "ending_state_usable": True,
        }
    }
    resp = client.post(f"/api/v1/review/candidates/{data['candidate_id']}/approve-and-continue", json=payload)
    assert resp.status_code == 422
    assert "ending confirmation is required" in resp.json()["detail"]


def test_speaker_fix_rejected_on_start_clip(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.REVIEW_PENDING, has_video=True)

    payload = {
        "reasons": ["SPEAKER_CARRYOVER"],
        "retry_action": "SPEAKER_FIX_5CTX",
    }
    resp = client.post(f"/api/v1/review/candidates/{data['candidate_id']}/reject-and-retry", json=payload)
    assert resp.status_code == 400
    assert "not eligible for START clips" in resp.json()["detail"]


def test_reject_and_reroll_marks_parent_rejected(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.REVIEW_PENDING, has_video=True)

    from h3_studio.production.continuous_production import ContinuousProductionResult
    mock_res = ContinuousProductionResult(run_id=uuid.uuid4(), candidate_id=uuid.uuid4(), render_submitted=True, status="SUBMITTED")

    with patch("h3_studio.production.continuous_production.auto_produce_next", return_value=mock_res):
        payload = {
            "reasons": ["VISUAL_GLITCH"],
            "review_notes": "Reroll with new seed",
            "retry_action": "REROLL",
        }
        resp = client.post(f"/api/v1/review/candidates/{data['candidate_id']}/reject-and-retry", json=payload)
        assert resp.status_code == 200

        with app.state.session_factory() as session:
            cand = session.get(Candidate, data["candidate_id"])
            assert cand is not None
            assert cand.status == CandidateStatus.REJECTED
            assert "VISUAL_GLITCH" in (cand.rejection_reason or "")


def test_reject_and_rewrite_marks_parent_rejected(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    client = TestClient(app)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.REVIEW_PENDING, has_video=True)

    from h3_studio.production.continuous_production import ContinuousProductionResult
    mock_res = ContinuousProductionResult(run_id=uuid.uuid4(), candidate_id=uuid.uuid4(), render_submitted=True, status="SUBMITTED")

    with patch("h3_studio.production.continuous_production.auto_produce_next", return_value=mock_res):
        payload = {
            "reasons": ["STORY_BEAT_INCONSISTENCY", "IDENTITY_DRIFT"],
            "review_notes": "Rewrite spec for better blocking",
            "retry_action": "REWRITE",
        }
        resp = client.post(f"/api/v1/review/candidates/{data['candidate_id']}/reject-and-retry", json=payload)
        assert resp.status_code == 200

        with app.state.session_factory() as session:
            cand = session.get(Candidate, data["candidate_id"])
            assert cand is not None
            assert cand.status == CandidateStatus.REJECTED


@pytest.mark.asyncio
async def test_auto_produce_next_episode_complete_stops_cleanly(tmp_path: Path) -> None:
    from h3_studio.production.continuous_production import auto_produce_next

    app = _make_app(tmp_path)
    data = _seed_candidate_fixture(app, clip_index=1, candidate_status=CandidateStatus.APPROVED, has_video=True, is_canonical=True)

    # Create a dummy target with EPISODE_COMPLETE status
    mock_target = MagicMock()
    mock_target.story_position = {"status": "EPISODE_COMPLETE"}
    mock_target.snapshot.return_value = {"status": "EPISODE_COMPLETE"}
    mock_target.target_clip_id = None

    req = MagicMock()
    req.app = app

    with patch("h3_studio.production.continuous_production.resolve_next_production_target", return_value=mock_target):
        res = await auto_produce_next(
            req,
            data["episode_id"],
            idempotency_key=f"test-complete-{uuid.uuid4()}",
            trigger="AUTO_APPROVE",
        )
        assert res.status == "EPISODE_COMPLETE"
        assert res.candidate_id is None
        assert res.render_submitted is False

