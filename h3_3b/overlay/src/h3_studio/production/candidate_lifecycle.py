"""Safe lifecycle operations for prepared Candidate history."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, RenderJob
from h3_studio.domain.enums import CandidateStatus, RenderJobStatus
from h3_studio.domain.state_machine import assert_render_job_transition


class CandidateLifecycleError(ValueError):
    """Raised when a lifecycle operation cannot preserve production history."""


def start_fresh_production_attempt(session: Session, clip_id: uuid.UUID) -> dict[str, object]:
    """Retire only unused active attempts and leave all snapshots untouched."""
    clip = session.get(Clip, clip_id)
    if clip is None:
        raise CandidateLifecycleError("clip does not exist")
    active_jobs = list(
        session.scalars(
            select(RenderJob)
            .join(RenderJob.candidate)
            .where(
                Candidate.clip_id == clip_id,
                RenderJob.status.in_(
                    (
                        RenderJobStatus.QUEUED,
                        RenderJobStatus.SUBMITTED,
                        RenderJobStatus.RUNNING,
                        RenderJobStatus.CANCEL_REQUESTED,
                    )
                ),
            )
        )
    )
    if active_jobs:
        raise CandidateLifecycleError("an active render job must finish before starting fresh")

    now = datetime.now(UTC)
    superseded: list[str] = []
    cancelled_jobs: list[str] = []
    candidates = list(
        session.scalars(
            select(Candidate).where(
                Candidate.clip_id == clip_id,
                Candidate.superseded_at.is_(None),
                Candidate.status.in_((CandidateStatus.PLANNED, CandidateStatus.PREPARED)),
            )
        )
    )
    for candidate in candidates:
        if candidate.status is CandidateStatus.PREPARED:
            if candidate.clip.canonical_candidate_id == candidate.id:
                continue
            candidate.superseded_at = now
            candidate.superseded_reason = "operator started a fresh production attempt"
            superseded.append(str(candidate.id))
        for job in candidate.render_jobs:
            if job.status is RenderJobStatus.CREATED:
                assert_render_job_transition(job.status, RenderJobStatus.CANCELLED)
                job.status = RenderJobStatus.CANCELLED
                job.cancelled_at = now
                job.error_code = "SUPERSEDED_PRODUCTION_ATTEMPT"
                job.error_message = "Render job closed when operator started a fresh attempt."
                cancelled_jobs.append(str(job.id))

    session.commit()
    return {
        "clip_id": str(clip_id),
        "superseded_candidate_ids": superseded,
        "cancelled_job_ids": cancelled_jobs,
    }


def supersede_reviewed_candidate(
    session: Session, candidate_id: uuid.UUID, *, reason: str
) -> dict[str, object]:
    """Retire a rendered/reviewed Candidate so its Clip can generate another.

    This is distinct from rejection. Rejection is a human review verdict on
    the Candidate's content ("this take is wrong"). Superseding is an
    operator lifecycle action ("we are trying another approach; this take
    is retired from the active slot but stays exactly as it is"). A
    superseded Candidate's own fields -- status, final_prompt, evidence --
    are never modified; only ``superseded_at``/``superseded_reason`` are
    set, the same orthogonal marker ``start_fresh_production_attempt``
    already uses for PLANNED/PREPARED candidates. This extends that same
    marker to any candidate up to and including REVIEW_PENDING, so an
    operator can generate a comparison Candidate without rejecting or
    deleting a Candidate that is still valid evidence (e.g. a human-approved
    take whose *prompt* is being independently re-derived to prove a
    different code path produces it).

    Never allowed:
      * superseding the Clip's current canonical Candidate -- a canonical
        take is retired only through re-review/rejection, never this path;
      * superseding a Candidate that is already REJECTED or already has
        ``superseded_at`` set (idempotency -- no double-supersede).

    The Clip itself is freed the same way rejection frees it (its status
    returns to PROMPT_READY through the same
    ``assert_clip_transition`` state-machine check ``reject_candidate``
    uses in ``candidate_review.py``) -- otherwise a Clip left at
    REVIEW_PENDING would still refuse ``prepare_candidate_generation``
    for a fresh attempt even after the blocking Candidate is superseded.
    """
    from h3_studio.domain.enums import ClipStatus
    from h3_studio.domain.state_machine import assert_clip_transition

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise CandidateLifecycleError("candidate does not exist")
    if not reason.strip():
        raise CandidateLifecycleError("a supersede reason is required")
    clip = session.get(Clip, candidate.clip_id)
    if clip is not None and clip.canonical_candidate_id == candidate.id:
        raise CandidateLifecycleError(
            "cannot supersede the Clip's canonical candidate; "
            "canonical status changes only through review/rejection"
        )
    if candidate.status is CandidateStatus.REJECTED:
        raise CandidateLifecycleError("candidate is already REJECTED, cannot supersede")
    if candidate.superseded_at is not None:
        raise CandidateLifecycleError("candidate is already superseded")

    now = datetime.now(UTC)
    candidate.superseded_at = now
    candidate.superseded_reason = reason
    if clip is not None and clip.status is not ClipStatus.PROMPT_READY:
        assert_clip_transition(clip.status, ClipStatus.PROMPT_READY)
        clip.status = ClipStatus.PROMPT_READY
    cancelled_jobs: list[str] = []
    for job in candidate.render_jobs:
        if job.status in (
            RenderJobStatus.QUEUED,
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
            RenderJobStatus.CANCEL_REQUESTED,
        ):
            raise CandidateLifecycleError(
                "an active render job must finish before superseding this candidate"
            )
        if job.status is RenderJobStatus.CREATED:
            assert_render_job_transition(job.status, RenderJobStatus.CANCELLED)
            job.status = RenderJobStatus.CANCELLED
            job.cancelled_at = now
            job.error_code = "SUPERSEDED_REVIEWED_CANDIDATE"
            job.error_message = "Render job closed when operator superseded this candidate."
            cancelled_jobs.append(str(job.id))

    session.commit()
    return {
        "candidate_id": str(candidate_id),
        "clip_id": str(candidate.clip_id),
        "superseded_reason": reason,
        "cancelled_job_ids": cancelled_jobs,
    }
