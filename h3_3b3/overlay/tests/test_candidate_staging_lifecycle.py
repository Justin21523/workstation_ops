import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from h3_studio.db.models import Candidate, Clip, Episode, Project, RenderJob
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.production.candidate_lifecycle import (
    CandidateLifecycleError,
    start_fresh_production_attempt,
    supersede_reviewed_candidate,
)
from h3_studio.production.production_context import build_candidate_render_preflight
from h3_studio.production.reference_staging import stage_candidate_references


def _candidate(
    session, tmp_path: Path, *, status: CandidateStatus = CandidateStatus.PREPARED
) -> Candidate:
    project = Project(name="Staging", slug="staging", settings_json={})
    episode = Episode(project=project, episode_number=1, title="Episode")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    source = tmp_path / "references" / "entity.png"
    source.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        source.write_bytes(b"reference")
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=status,
        workflow_snapshot_json={
            "api_prompt": {},
            "metadata": {
                "reference_snapshot": [
                    {
                        "reference_id": "reference-1",
                        "reference_version": 1,
                        "input_path": "references/entity.png",
                        "checksum": hashlib.sha256(b"reference").hexdigest(),
                        "media_type": "IMAGE",
                        "slot_kind": "PICTURE",
                        "slot_index": 1,
                    }
                ],
                "video_output_target": "h3_studio/candidates/clip_001/candidate_001",
                "latent_output_target": "h3_studio/latents/clip_001/candidate_001",
            },
        },
    )
    session.add(candidate)
    session.commit()
    return candidate


def test_staging_is_idempotent_and_preserves_checksum(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path)
    result = stage_candidate_references(
        candidate,
        project_root=tmp_path,
        input_root=tmp_path / "comfy-input",
    )
    assert result["ready"] is True
    staged = list((tmp_path / "comfy-input").glob("h3_studio_*.png"))
    assert len(staged) == 1
    assert staged[0].read_bytes() == b"reference"
    second = stage_candidate_references(
        candidate,
        project_root=tmp_path,
        input_root=tmp_path / "comfy-input",
    )
    assert second["staged"] == 1


def test_start_fresh_preserves_candidate_and_closes_created_job(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path)
    job = RenderJob(candidate=candidate, attempt_number=1, backend_key="test")
    session.add(job)
    session.commit()
    result = start_fresh_production_attempt(session, candidate.clip_id)
    session.refresh(candidate)
    session.refresh(job)
    assert result["superseded_candidate_ids"] == [str(candidate.id)]
    assert candidate.status is CandidateStatus.PREPARED
    assert candidate.superseded_at is not None
    assert job.status is RenderJobStatus.CANCELLED
    assert job.cancelled_at is not None


def test_preflight_rejects_superseded_candidate(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path)
    candidate.superseded_at = datetime.now(UTC)
    session.commit()
    result = build_candidate_render_preflight(
        candidate,
        application_settings=None,
        runtime={"comfyui_available": True},
    )
    assert result["ready"] is False
    assert any(item["code"] == "CANDIDATE_NOT_PREPARED" for item in result["blockers"])


def test_supersede_reviewed_candidate_preserves_fields_and_frees_clip(
    session, tmp_path: Path
) -> None:
    candidate = _candidate(session, tmp_path, status=CandidateStatus.REVIEW_PENDING)
    candidate.final_prompt = "subject_definitions:\n<Subject 1> is luca from <Picture 1>."
    candidate.clip.status = ClipStatus.REVIEW_PENDING
    session.commit()
    original_prompt = candidate.final_prompt
    original_status = candidate.status

    result = supersede_reviewed_candidate(
        session,
        candidate.id,
        reason="operator generating a live-compiler comparison Candidate",
    )
    session.refresh(candidate)

    assert result["candidate_id"] == str(candidate.id)
    assert candidate.superseded_at is not None
    assert candidate.superseded_reason == (
        "operator generating a live-compiler comparison Candidate"
    )
    # Own fields are untouched -- this is not a rejection.
    assert candidate.status is original_status
    assert candidate.final_prompt == original_prompt
    # The Clip is freed back to PROMPT_READY, same as the reject_candidate
    # path does -- otherwise prepare_candidate_generation would still
    # refuse a new attempt even after the blocking Candidate is superseded.
    assert candidate.clip.status is ClipStatus.PROMPT_READY

    # The Clip is now free of an "active" Candidate blocking a new one --
    # mirrors the exact query candidate_generation.py's active-candidate
    # check uses.
    from sqlalchemy import select

    active = session.scalar(
        select(Candidate).where(
            Candidate.clip_id == candidate.clip_id,
            Candidate.status.in_(
                (
                    CandidateStatus.PLANNED,
                    CandidateStatus.PREPARED,
                    CandidateStatus.QUEUED,
                    CandidateStatus.GENERATING,
                    CandidateStatus.RENDERED,
                    CandidateStatus.REVIEW_PENDING,
                )
            ),
            Candidate.superseded_at.is_(None),
        )
    )
    assert active is None


def test_supersede_rejects_already_rejected_candidate(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path, status=CandidateStatus.REJECTED)
    session.commit()
    with pytest.raises(CandidateLifecycleError, match="already REJECTED"):
        supersede_reviewed_candidate(session, candidate.id, reason="retry")


def test_supersede_rejects_double_supersede(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path, status=CandidateStatus.REVIEW_PENDING)
    session.commit()
    supersede_reviewed_candidate(session, candidate.id, reason="first supersede")
    with pytest.raises(CandidateLifecycleError, match="already superseded"):
        supersede_reviewed_candidate(session, candidate.id, reason="second supersede")


def test_supersede_rejects_canonical_candidate(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path, status=CandidateStatus.APPROVED)
    candidate.clip.canonical_candidate_id = candidate.id
    session.commit()
    with pytest.raises(CandidateLifecycleError, match="canonical candidate"):
        supersede_reviewed_candidate(session, candidate.id, reason="try to bypass")


def test_supersede_requires_nonempty_reason(session, tmp_path: Path) -> None:
    candidate = _candidate(session, tmp_path, status=CandidateStatus.REVIEW_PENDING)
    session.commit()
    with pytest.raises(CandidateLifecycleError, match="reason is required"):
        supersede_reviewed_candidate(session, candidate.id, reason="   ")


def test_supersede_missing_candidate_raises(session) -> None:
    with pytest.raises(CandidateLifecycleError, match="does not exist"):
        supersede_reviewed_candidate(session, uuid.uuid4(), reason="anything")
