from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from h3_studio.db.models import RenderJob
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
)
from h3_studio.domain.state_machine import (
    assert_candidate_transition,
    assert_clip_transition,
    assert_render_job_transition,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import JobResult, JobState
from h3_studio.production.candidate_generation import (
    sync_candidate_generation,
)


class CandidateRecoveryError(ValueError):
    """Raised when Candidate generation recovery cannot be applied safely."""


@dataclass(frozen=True)
class RecoveryItem:
    """One startup-recovery reconciliation result."""

    render_job_id: uuid.UUID
    outcome: str
    backend_state: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class RecoverySummary:
    """Aggregate result for one active RenderJob recovery scan."""

    scanned: int
    reconciled: int
    unresolved: int
    interrupted: int
    failed: int
    items: tuple[RecoveryItem, ...]


async def recover_uncertain_submission(
    session: Session,
    client: ComfyUIClient,
    render_job_id: uuid.UUID,
) -> JobResult | None:
    """
    Reconcile one submission whose ComfyUI acceptance was uncertain.

    A deterministic submission_client_id is used to search ComfyUI queue and
    history. If the original prompt is found, its real prompt_id is attached
    to the existing RenderJob and normal generation synchronization resumes.

    None means the original submission could not currently be proven from
    ComfyUI queue/history. It is deliberately NOT permission to resubmit.
    """

    render_job = session.get(RenderJob, render_job_id)
    if render_job is None:
        raise CandidateRecoveryError("render job does not exist")

    candidate = render_job.candidate
    clip = candidate.clip

    if render_job.status is not RenderJobStatus.QUEUED:
        raise CandidateRecoveryError(
            "uncertain submission recovery requires a QUEUED render job; "
            f"found {render_job.status.value}"
        )

    if render_job.external_job_id is not None:
        raise CandidateRecoveryError(
            "uncertain submission render job already has an external job id"
        )

    if render_job.error_code != "SUBMISSION_UNCERTAIN":
        raise CandidateRecoveryError("render job is not marked SUBMISSION_UNCERTAIN")

    if candidate.status is not CandidateStatus.QUEUED:
        raise CandidateRecoveryError(
            f"uncertain submission Candidate must be QUEUED; found {candidate.status.value}"
        )

    if clip.status is not ClipStatus.PROMPT_READY:
        raise CandidateRecoveryError(
            f"uncertain submission Clip must be PROMPT_READY; found {clip.status.value}"
        )

    metadata = dict(render_job.output_metadata_json)

    client_id = metadata.get("submission_client_id")
    if not isinstance(client_id, str) or not client_id.strip():
        raise CandidateRecoveryError("uncertain submission has no valid submission client id")

    expected_client_id = f"h3-studio-{render_job.id}"
    if client_id != expected_client_id:
        raise CandidateRecoveryError("uncertain submission client id does not match the RenderJob")

    if metadata.get("submission_outcome") != "UNCERTAIN":
        raise CandidateRecoveryError("render job has inconsistent uncertain submission metadata")

    result = await client.find_job_by_client_id(client_id)

    recovery_checked_at = _utcnow()

    if result is None:
        metadata["recovery_outcome"] = "UNRESOLVED"
        metadata["recovery_checked_at"] = recovery_checked_at.isoformat()
        render_job.output_metadata_json = metadata

        _commit(session)
        return None

    prompt_id = result.prompt_id.strip()
    if not prompt_id:
        raise CandidateRecoveryError("recovered ComfyUI job has an empty prompt id")

    assert_render_job_transition(
        render_job.status,
        RenderJobStatus.SUBMITTED,
    )
    assert_candidate_transition(
        candidate.status,
        CandidateStatus.GENERATING,
    )
    assert_clip_transition(
        clip.status,
        ClipStatus.GENERATING,
    )

    render_job.status = RenderJobStatus.SUBMITTED
    render_job.external_job_id = prompt_id
    render_job.error_code = None
    render_job.error_message = None

    candidate.status = CandidateStatus.GENERATING
    clip.status = ClipStatus.GENERATING

    metadata["submission_outcome"] = "RECOVERED"
    metadata["recovery_outcome"] = "REATTACHED"
    metadata["recovered_prompt_id"] = prompt_id
    metadata["recovered_backend_state"] = result.state.value
    metadata["recovery_checked_at"] = recovery_checked_at.isoformat()
    render_job.output_metadata_json = metadata

    _commit(session)

    return await sync_candidate_generation(
        session,
        client,
        render_job.id,
    )


async def recover_known_submission(
    session: Session,
    client: ComfyUIClient,
    render_job_id: uuid.UUID,
) -> JobResult:
    """
    Reconcile one RenderJob whose ComfyUI prompt_id is already known.

    SUBMITTED and RUNNING jobs reuse the normal generation synchronizer.
    INTERRUPTED jobs may be reattached to that same known prompt.

    If ComfyUI no longer exposes the prompt in either queue or history, only
    the RenderJob becomes INTERRUPTED. Candidate and Clip remain GENERATING
    because the render attempt is unresolved rather than conclusively failed.

    This function never submits a new workflow.
    """

    render_job = session.get(RenderJob, render_job_id)
    if render_job is None:
        raise CandidateRecoveryError("render job does not exist")

    if render_job.status not in {
        RenderJobStatus.SUBMITTED,
        RenderJobStatus.RUNNING,
        RenderJobStatus.INTERRUPTED,
    }:
        raise CandidateRecoveryError(
            "known submission recovery requires a SUBMITTED, RUNNING, "
            "or INTERRUPTED render job; "
            f"found {render_job.status.value}"
        )

    prompt_id = (render_job.external_job_id or "").strip()
    if not prompt_id:
        raise CandidateRecoveryError("known submission recovery requires an external job id")

    candidate = render_job.candidate
    clip = candidate.clip

    if candidate.status is not CandidateStatus.GENERATING:
        raise CandidateRecoveryError(
            f"known submission Candidate must be GENERATING; found {candidate.status.value}"
        )

    if clip.status is not ClipStatus.GENERATING:
        raise CandidateRecoveryError(
            f"known submission Clip must be GENERATING; found {clip.status.value}"
        )

    was_interrupted = render_job.status is RenderJobStatus.INTERRUPTED

    if was_interrupted:
        assert_render_job_transition(
            render_job.status,
            RenderJobStatus.SUBMITTED,
        )
        render_job.status = RenderJobStatus.SUBMITTED
        render_job.error_code = None
        render_job.error_message = None

        metadata = dict(render_job.output_metadata_json)
        metadata["recovery_outcome"] = "REATTACHING"
        metadata["recovery_checked_at"] = _utcnow().isoformat()
        render_job.output_metadata_json = metadata

        _commit(session)

    result = await sync_candidate_generation(
        session,
        client,
        render_job.id,
    )

    recovery_checked_at = _utcnow()

    if result.state is JobState.NOT_FOUND:
        if render_job.status is not RenderJobStatus.INTERRUPTED:
            assert_render_job_transition(
                render_job.status,
                RenderJobStatus.INTERRUPTED,
            )
            render_job.status = RenderJobStatus.INTERRUPTED

        render_job.error_code = "RECOVERY_JOB_NOT_FOUND"
        render_job.error_message = "ComfyUI no longer exposes the known prompt in queue or history"

        metadata = dict(render_job.output_metadata_json)
        metadata["last_backend_state"] = JobState.NOT_FOUND.value
        metadata["recovery_outcome"] = "INTERRUPTED"
        metadata["recovery_checked_at"] = recovery_checked_at.isoformat()
        render_job.output_metadata_json = metadata

        _commit(session)
        return result

    metadata = dict(render_job.output_metadata_json)
    metadata["recovery_outcome"] = "REATTACHED" if was_interrupted else "RECONCILED"
    metadata["recovered_backend_state"] = result.state.value
    metadata["recovery_checked_at"] = recovery_checked_at.isoformat()
    render_job.output_metadata_json = metadata

    _commit(session)
    return result


async def recover_active_render_jobs(
    session: Session,
    client: ComfyUIClient,
) -> RecoverySummary:
    """
    Reconcile all RenderJobs that require crash/startup recovery.

    Eligible jobs are:

    - QUEUED jobs explicitly marked SUBMISSION_UNCERTAIN.
    - SUBMITTED jobs with a known external ComfyUI prompt.
    - RUNNING jobs with a known external ComfyUI prompt.
    - INTERRUPTED jobs that may reattach to the same known prompt.

    Terminal and unrelated QUEUED jobs are intentionally ignored.

    Recovery is isolated per RenderJob. One malformed or unavailable job is
    reported as FAILED in the summary without preventing later jobs from
    being reconciled.

    This coordinator never submits a new workflow.
    """

    eligible_job_ids = tuple(
        session.scalars(
            select(RenderJob.id)
            .where(
                or_(
                    and_(
                        RenderJob.status == RenderJobStatus.QUEUED,
                        RenderJob.error_code == "SUBMISSION_UNCERTAIN",
                    ),
                    RenderJob.status.in_(
                        (
                            RenderJobStatus.SUBMITTED,
                            RenderJobStatus.RUNNING,
                            RenderJobStatus.INTERRUPTED,
                        )
                    ),
                )
            )
            .order_by(RenderJob.created_at, RenderJob.id)
        )
    )

    items: list[RecoveryItem] = []

    for render_job_id in eligible_job_ids:
        try:
            render_job = session.get(RenderJob, render_job_id)
            if render_job is None:
                raise CandidateRecoveryError("render job disappeared during recovery")

            if render_job.status is RenderJobStatus.QUEUED:
                result = await recover_uncertain_submission(
                    session,
                    client,
                    render_job_id,
                )

                if result is None:
                    items.append(
                        RecoveryItem(
                            render_job_id=render_job_id,
                            outcome="UNRESOLVED",
                        )
                    )
                    continue

                # The uncertain submission was correlated, but it may have
                # disappeared between correlation and synchronization.
                # Apply the known-prompt policy before leaving the scan.
                if result.state is JobState.NOT_FOUND:
                    result = await recover_known_submission(
                        session,
                        client,
                        render_job_id,
                    )
            else:
                result = await recover_known_submission(
                    session,
                    client,
                    render_job_id,
                )

            refreshed_job = session.get(RenderJob, render_job_id)
            if refreshed_job is None:
                raise CandidateRecoveryError("render job disappeared after recovery")

            if refreshed_job.status is RenderJobStatus.INTERRUPTED:
                outcome = "INTERRUPTED"
                error = refreshed_job.error_message or refreshed_job.error_code
            elif refreshed_job.status is RenderJobStatus.FAILED:
                outcome = "FAILED"
                error = refreshed_job.error_message or refreshed_job.error_code
            else:
                outcome = "RECONCILED"
                error = None

            items.append(
                RecoveryItem(
                    render_job_id=render_job_id,
                    outcome=outcome,
                    backend_state=result.state.value,
                    error=error,
                )
            )

        except Exception as exc:
            session.rollback()
            items.append(
                RecoveryItem(
                    render_job_id=render_job_id,
                    outcome="FAILED",
                    error=f"{type(exc).__name__}: {exc}",
                )
            )

    return RecoverySummary(
        scanned=len(eligible_job_ids),
        reconciled=sum(item.outcome == "RECONCILED" for item in items),
        unresolved=sum(item.outcome == "UNRESOLVED" for item in items),
        interrupted=sum(item.outcome == "INTERRUPTED" for item in items),
        failed=sum(item.outcome == "FAILED" for item in items),
        items=tuple(items),
    )


def _commit(session: Session) -> None:
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)
