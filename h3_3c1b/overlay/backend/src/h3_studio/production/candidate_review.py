from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.domain.state_machine import (
    assert_candidate_transition,
    assert_clip_transition,
)
from h3_studio.notifications import enqueue_notification


class CandidateReviewError(ValueError):
    """Raised when a Candidate review action cannot be applied safely."""


def reject_candidate(
    session: Session,
    candidate_id: uuid.UUID,
    *,
    reason: str,
    review_notes: str | None = None,
) -> Candidate:
    """
    Reject one review-pending Candidate.

    Rejection never creates or modifies canonical artifacts. The Clip returns
    to PROMPT_READY so a later Candidate can be generated.
    """

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateReviewError("candidate does not exist")

    normalized_reason = reason.strip()
    if not normalized_reason:
        raise CandidateReviewError("rejection reason must not be empty")

    normalized_notes = review_notes.strip() if review_notes is not None else None
    if normalized_notes == "":
        normalized_notes = None

    if candidate.status is CandidateStatus.REJECTED:
        if (
            candidate.rejection_reason == normalized_reason
            and candidate.review_notes == normalized_notes
        ):
            return candidate

        raise CandidateReviewError("candidate is already rejected with different review data")

    if candidate.status is not CandidateStatus.REVIEW_PENDING:
        raise CandidateReviewError(
            f"candidate must be REVIEW_PENDING before rejection; found {candidate.status.value}"
        )

    clip = candidate.clip

    if clip.status is not ClipStatus.REVIEW_PENDING:
        raise CandidateReviewError(
            f"clip must be REVIEW_PENDING before rejection; found {clip.status.value}"
        )

    if clip.canonical_candidate_id is not None:
        raise CandidateReviewError(
            "review-pending clip must not already have a canonical candidate"
        )

    if candidate.canonical_video_path is not None or candidate.canonical_latent_path is not None:
        raise CandidateReviewError(
            "review-pending candidate must not already have canonical artifacts"
        )

    assert_candidate_transition(
        candidate.status,
        CandidateStatus.REJECTED,
    )
    assert_clip_transition(
        clip.status,
        ClipStatus.PROMPT_READY,
    )

    candidate.status = CandidateStatus.REJECTED
    candidate.rejection_reason = normalized_reason
    candidate.review_notes = normalized_notes
    candidate.rejected_at = _utcnow()

    clip.status = ClipStatus.PROMPT_READY

    enqueue_notification(
        session,
        event_key=f"candidate-rejected:{candidate.id}",
        event_type="CANDIDATE_REJECTED",
        severity="ACTION_REQUIRED",
        title="Candidate rejected",
        body=f"Clip {clip.clip_index}, Candidate {candidate.candidate_number} was rejected.",
        target={"candidate_id": str(candidate.id), "clip_id": str(clip.id)},
        channels=("desktop", "telegram"),
    )

    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return candidate


def select_candidate_for_review(
    session: Session,
    candidate_id: uuid.UUID,
    *,
    review_notes: str | None = None,
) -> Candidate:
    """Restore a rendered REJECTED sibling Candidate back to REVIEW_PENDING (Best-of-N selection).

    Only valid before canonicalization (``clip.canonical_candidate_id is None``).
    Any existing sibling ``REVIEW_PENDING`` Candidate on the same Clip is rejected first so
    each Clip keeps at most one active ``REVIEW_PENDING`` Candidate.
    """

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateReviewError("candidate does not exist")

    clip = candidate.clip
    if clip.canonical_candidate_id is not None:
        raise CandidateReviewError("clip already has a canonical candidate")

    if candidate.rendered_at is None:
        raise CandidateReviewError("candidate must be rendered before selection for review")

    if candidate.status not in {CandidateStatus.REJECTED, CandidateStatus.REVIEW_PENDING}:
        raise CandidateReviewError(
            f"candidate must be REJECTED or REVIEW_PENDING; found {candidate.status.value}"
        )

    siblings = list(
        session.scalars(
            select(Candidate).where(
                Candidate.clip_id == clip.id,
                Candidate.id != candidate.id,
                Candidate.status == CandidateStatus.REVIEW_PENDING,
            )
        )
    )
    now = _utcnow()
    for sibling in siblings:
        assert_candidate_transition(sibling.status, CandidateStatus.REJECTED)
        sibling.status = CandidateStatus.REJECTED
        sibling.rejection_reason = "Superseded by best-of-N review selection"
        sibling.rejected_at = now

    if candidate.status is CandidateStatus.REJECTED:
        assert_candidate_transition(candidate.status, CandidateStatus.REVIEW_PENDING)
        candidate.status = CandidateStatus.REVIEW_PENDING
        candidate.rejection_reason = None
        candidate.rejected_at = None

    if review_notes is not None:
        normalized_notes = review_notes.strip() or None
        candidate.review_notes = normalized_notes

    if clip.status is not ClipStatus.REVIEW_PENDING:
        assert_clip_transition(clip.status, ClipStatus.REVIEW_PENDING)
        clip.status = ClipStatus.REVIEW_PENDING

    try:
        session.commit()
    except Exception:
        session.rollback()
        raise

    return candidate


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)
