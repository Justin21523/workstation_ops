from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.models import (
    Candidate,
    PipelineRun,
    PipelineRunEvent,
    ProductionCommand,
    RenderJob,
)
from h3_studio.domain.enums import CandidateStatus, RenderJobStatus
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.types import JobResult
from h3_studio.integrations.runtime.gpu_lease import GPULease, GPULeaseBusyError
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    restore_prepared_candidate_generation,
    submit_prepared_candidate_generation,
)
from h3_studio.production.stages import touch_command

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RenderWorkerSummary:
    scanned: int
    submitted: int
    failed: int
    candidate_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class RenderSyncItem:
    render_job_id: uuid.UUID
    candidate_id: uuid.UUID
    result: JobResult | None
    render_job_status: RenderJobStatus
    failed: bool = False
    error_message: str | None = None


@dataclass(frozen=True)
class RenderSyncSummary:
    scanned: int
    synchronized: int
    failed: int
    items: tuple[RenderSyncItem, ...]


@dataclass(frozen=True)
class RenderCycleSummary:
    submission: RenderWorkerSummary
    synchronization: RenderSyncSummary


async def submit_queued_render_jobs(
    session_factory: sessionmaker[Session],
    client: ComfyUIClient,
    *,
    limit: int = 1,
    comfyui_root: Path | None = None,
) -> RenderWorkerSummary:
    """Submit durable queued jobs; never synchronizes or approves them."""

    if limit < 1:
        raise ValueError("limit must be positive")
    with session_factory() as session:
        jobs = list(
            session.scalars(
                select(RenderJob)
                .where(
                    RenderJob.status == RenderJobStatus.QUEUED,
                    Candidate.status == CandidateStatus.QUEUED,
                    RenderJob.render_authorized_at.is_not(None),
                    RenderJob.paused_at.is_(None),
                )
                .join(RenderJob.candidate)
                .order_by(RenderJob.created_at)
                .limit(limit)
            )
        )
        submitted: list[uuid.UUID] = []
        failed = 0
        for job in jobs:
            try:
                prepared = restore_prepared_candidate_generation(session, job.candidate_id)
                await submit_prepared_candidate_generation(
                    session, client, prepared, comfyui_root=comfyui_root,
                )
                submitted.append(job.candidate_id)
            except CandidateGenerationError:
                failed += 1
        return RenderWorkerSummary(
            scanned=len(jobs),
            submitted=len(submitted),
            failed=failed,
            candidate_ids=tuple(submitted),
        )


async def sync_active_render_jobs(
    session_factory: sessionmaker[Session],
    client: ComfyUIClient,
    *,
    limit: int = 4,
    output_root: Path | None = None,
    evidence_root: Path | None = None,
) -> RenderSyncSummary:
    """Synchronize durable active jobs without approving any Candidate.

    A worker tick is intentionally bounded and idempotent.  A malformed job
    is reported as a per-item failure so one bad record cannot starve the rest
    of the queue.  Transport failures are propagated to the caller because a
    later tick must retry after ComfyUI becomes reachable again.
    """

    if limit < 1:
        raise ValueError("limit must be positive")

    with session_factory() as session:
        jobs = list(
            session.scalars(
                select(RenderJob)
                .where(RenderJob.status.in_((RenderJobStatus.SUBMITTED, RenderJobStatus.RUNNING)))
                .order_by(RenderJob.created_at)
                .limit(limit)
            )
        )
        items: list[RenderSyncItem] = []
        synchronized = 0
        failed = 0

        from h3_studio.production.candidate_generation import (
            CandidateGenerationError,
            sync_candidate_generation,
        )

        for job in jobs:
            try:
                result = await sync_candidate_generation(
                    session,
                    client,
                    job.id,
                    output_root=output_root,
                    evidence_root=evidence_root,
                )
            except CandidateGenerationError as exc:
                failed += 1
                command = session.scalar(
                    select(ProductionCommand).where(
                        ProductionCommand.candidate_id == job.candidate_id
                    ).order_by(ProductionCommand.created_at.desc())
                )
                if command is not None and command.status not in {"COMPLETE", "REVIEW_PENDING"}:
                    touch_command(
                        session,
                        command,
                        stage="COLLECTING",
                        status="RECOVERABLE",
                        error_code="RENDER_SYNC_FAILED",
                        safe_diagnostic=str(exc),
                        checkpoint={"render_job_id": str(job.id)},
                    )
                    command.status = "FAILED_RETRYABLE"
                    command.current_stage = "COLLECTING"
                    command.error_code = "RENDER_SYNC_FAILED"
                    command.error_message = str(exc)[:4000]
                    command.retryable = True
                    command.retry_strategy = "RESUME_RENDER"
                    command.failure_evidence_json = {
                        **dict(command.failure_evidence_json or {}),
                        "error_type": type(exc).__name__,
                        "error_message": str(exc)[:1000],
                    }
                    command.last_transition_at = datetime.now()
                    session.commit()
                items.append(
                    RenderSyncItem(
                        render_job_id=job.id,
                        candidate_id=job.candidate_id,
                        result=None,
                        render_job_status=job.status,
                        failed=True,
                        error_message=str(exc),
                    )
                )
                continue
            synchronized += 1
            run = session.scalar(
                select(PipelineRun)
                .where(
                    PipelineRun.candidate_id == job.candidate_id,
                    PipelineRun.status == "RUNNING",
                )
                .order_by(PipelineRun.created_at.desc())
            )
            if run is not None and result is not None:
                previous_stage = run.stage
                run.stage = "REVIEW_PENDING"
                run.status = "SUCCEEDED"
                run.last_successful_stage = "REVIEW_PENDING"
                run.completed_at = datetime.now()
                sequence = session.query(PipelineRunEvent).filter(
                    PipelineRunEvent.run_id == run.id
                ).count() + 1
                session.add(
                    PipelineRunEvent(
                        run_id=run.id,
                        sequence=sequence,
                        event_type="REVIEW_PENDING",
                        previous_status=previous_stage,
                        next_status="REVIEW_PENDING",
                        payload_json={"candidate_id": str(job.candidate_id)},
                        actor_type="SYSTEM",
                    )
                )
                command = session.scalar(
                    select(ProductionCommand).where(
                        ProductionCommand.candidate_id == job.candidate_id
                    ).order_by(ProductionCommand.created_at.desc())
                )
                if command is not None and command.status not in {"COMPLETE", "REVIEW_PENDING"}:
                    touch_command(
                        session,
                        command,
                        stage="POST_RENDER_QC",
                        status="REVIEW_PENDING",
                        checkpoint={"render_job_id": str(job.id), "candidate_id": str(job.candidate_id)},
                    )
                    command.status = "REVIEW_PENDING"
                    command.current_stage = "REVIEW_PENDING"
                    command.last_successful_stage = "REVIEW_PENDING"
                    command.retryable = False
                    command.retry_strategy = None
                    command.last_transition_at = datetime.now()
                    command.result_json = {
                        **dict(command.result_json or {}),
                        "phase_b_state": "REVIEW_PENDING",
                    }
                session.commit()
            items.append(
                RenderSyncItem(
                    render_job_id=job.id,
                    candidate_id=job.candidate_id,
                    result=result,
                    render_job_status=job.status,
                )
            )

        return RenderSyncSummary(
            scanned=len(jobs),
            synchronized=synchronized,
            failed=failed,
            items=tuple(items),
        )


async def process_render_cycle(
    session_factory: sessionmaker[Session],
    client: ComfyUIClient,
    *,
    submit_limit: int = 1,
    sync_limit: int = 4,
    gpu_lease_path: Path | None = None,
    output_root: Path | None = None,
    evidence_root: Path | None = None,
    release_comfyui_memory_after_sync: bool = True,
    comfyui_root: Path | None = None,
) -> RenderCycleSummary:
    """Run one bounded submit-then-sync tick for desktop automation."""
    lease = GPULease(gpu_lease_path, "RENDER:worker") if gpu_lease_path else None
    try:
        if lease is not None:
            lease.acquire()
        submission = await submit_queued_render_jobs(
            session_factory,
            client,
            limit=submit_limit,
            comfyui_root=comfyui_root,
        )
        synchronization = await sync_active_render_jobs(
            session_factory,
            client,
            limit=sync_limit,
            output_root=output_root,
            evidence_root=evidence_root,
        )
    except GPULeaseBusyError:
        return RenderCycleSummary(
            submission=RenderWorkerSummary(0, 0, 0, ()),
            synchronization=RenderSyncSummary(0, 0, 0, ()),
        )
    finally:
        if release_comfyui_memory_after_sync:
            # Cleanup belongs to the lifecycle, not only the success branch.
            # A failed submit/sync or cancelled worker must not leave the
            # previous render's model allocations resident for the next LLM
            # or ComfyUI operation.
            try:
                await client.free_memory()
            except Exception:
                logger.warning(
                    "ComfyUI model unload after render cycle did not complete",
                    exc_info=True,
                )
        if lease is not None:
            lease.release()
    return RenderCycleSummary(
        submission=submission,
        synchronization=synchronization,
    )
