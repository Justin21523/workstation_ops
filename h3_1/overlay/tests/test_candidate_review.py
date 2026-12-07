from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.candidate_review import (
    CandidateReviewError,
    reject_candidate,
)


def _review_pending_candidate(
    session: Session,
    *,
    slug: str,
) -> tuple[Project, Episode, Clip, Candidate]:
    project = Project(
        name="Review Project",
        slug=slug,
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Review Episode",
    )
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.REVIEW_PENDING,
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.REVIEW_PENDING,
        video_path="projects/demo/video/clip_001/candidate_001.mp4",
        latent_path="projects/demo/latent/clip_00001.safetensors",
    )

    session.add(project)
    session.flush()

    return project, episode, clip, candidate


def test_reject_candidate_persists_terminal_rejection_and_reopens_clip(
    session: Session,
) -> None:
    _project, episode, clip, candidate = _review_pending_candidate(
        session,
        slug="reject-success",
    )

    rejected = reject_candidate(
        session,
        candidate.id,
        reason="Speaker continuity is incorrect",
        review_notes="Rerender with corrected speaker handoff.",
    )

    candidate_id = rejected.id
    clip_id = clip.id
    episode_id = episode.id

    session.expire_all()

    persisted_candidate = session.get(Candidate, candidate_id)
    persisted_clip = session.get(Clip, clip_id)
    persisted_episode = session.get(Episode, episode_id)

    assert persisted_candidate is not None
    assert persisted_clip is not None
    assert persisted_episode is not None

    assert persisted_candidate.status is CandidateStatus.REJECTED
    assert persisted_candidate.rejection_reason == "Speaker continuity is incorrect"
    assert persisted_candidate.review_notes == "Rerender with corrected speaker handoff."
    assert persisted_candidate.rejected_at is not None

    assert persisted_clip.status is ClipStatus.PROMPT_READY

    assert persisted_clip.canonical_candidate_id is None
    assert persisted_candidate.canonical_video_path is None
    assert persisted_candidate.canonical_latent_path is None

    assert persisted_episode.last_canonical_clip_id is None


def test_same_rejection_request_is_idempotent(
    session: Session,
) -> None:
    _project, _episode, clip, candidate = _review_pending_candidate(
        session,
        slug="reject-idempotent",
    )

    first = reject_candidate(
        session,
        candidate.id,
        reason="Visual artifact",
        review_notes="Try another Candidate.",
    )
    first_rejected_at = first.rejected_at

    second = reject_candidate(
        session,
        candidate.id,
        reason="Visual artifact",
        review_notes="Try another Candidate.",
    )

    assert second.id == first.id
    assert second.status is CandidateStatus.REJECTED
    assert second.rejected_at == first_rejected_at
    assert clip.status is ClipStatus.PROMPT_READY


def test_conflicting_second_rejection_is_rejected(
    session: Session,
) -> None:
    _project, _episode, _clip, candidate = _review_pending_candidate(
        session,
        slug="reject-conflict",
    )

    reject_candidate(
        session,
        candidate.id,
        reason="Bad motion",
    )

    with pytest.raises(
        CandidateReviewError,
        match="already rejected with different review data",
    ):
        reject_candidate(
            session,
            candidate.id,
            reason="Different reason",
        )


def test_non_review_pending_candidate_cannot_be_rejected(
    session: Session,
) -> None:
    project = Project(
        name="Invalid Review",
        slug="invalid-review",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )
    clip = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.GENERATING,
    )
    candidate = Candidate(
        clip=clip,
        candidate_number=1,
        status=CandidateStatus.GENERATING,
    )

    session.add(project)
    session.flush()

    with pytest.raises(
        CandidateReviewError,
        match="must be REVIEW_PENDING",
    ):
        reject_candidate(
            session,
            candidate.id,
            reason="Must not be accepted yet",
        )

    assert candidate.status is CandidateStatus.GENERATING
    assert clip.status is ClipStatus.GENERATING
