from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from h3_studio.audit_log import record_operator_audit
from h3_studio.core.config import AppSettings
from h3_studio.db.models import RenderJob
from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus
from h3_studio.domain.state_machine import (
    assert_candidate_transition,
    assert_clip_transition,
    assert_render_job_transition,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.production.candidate_recovery import (
    CandidateRecoveryError,
    recover_known_submission,
    recover_uncertain_submission,
)
from h3_studio.production.continuous_production import resume_production_command

router = APIRouter(prefix="/recovery", tags=["recovery"])


class RecoveryJobResponse(BaseModel):
    render_job_id: uuid.UUID
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    render_job_status: RenderJobStatus
    candidate_status: CandidateStatus
    clip_status: ClipStatus
    external_job_id: str | None
    error_code: str | None
    error_message: str | None
    recovery_outcome: str | None
    recovery_checked_at: str | None


class RecoveryActionResponse(BaseModel):
    render_job_id: uuid.UUID
    outcome: str
    backend_state: str | None = None


class ProductionCommandResumeResponse(BaseModel):
    command_id: uuid.UUID
    status: str
    run_id: uuid.UUID | None = None
    candidate_id: uuid.UUID | None = None
    render_submitted: bool


def _job_response(job: RenderJob) -> RecoveryJobResponse:
    metadata = dict(job.output_metadata_json or {})
    checked = metadata.get("recovery_checked_at")
    return RecoveryJobResponse(
        render_job_id=job.id,
        candidate_id=job.candidate.id,
        clip_id=job.candidate.clip.id,
        render_job_status=job.status,
        candidate_status=job.candidate.status,
        clip_status=job.candidate.clip.status,
        external_job_id=job.external_job_id,
        error_code=job.error_code,
        error_message=job.error_message,
        recovery_outcome=metadata.get("recovery_outcome"),
        recovery_checked_at=checked if isinstance(checked, str) else None,
    )


@router.get("/status", response_model=list[RecoveryJobResponse])
def recovery_status(request: Request) -> list[RecoveryJobResponse]:
    with request.app.state.session_factory() as session:
        jobs = session.scalars(
            select(RenderJob)
            .where(
                RenderJob.status.in_(
                    (
                        RenderJobStatus.INTERRUPTED,
                        RenderJobStatus.SUBMITTED,
                        RenderJobStatus.RUNNING,
                    )
                )
                | (
                    (RenderJob.status == RenderJobStatus.QUEUED)
                    & (RenderJob.error_code == "SUBMISSION_UNCERTAIN")
                )
            )
            .order_by(RenderJob.created_at)
        ).all()
        return [_job_response(job) for job in jobs]


@router.post("/render-jobs/{render_job_id}/recheck", response_model=RecoveryActionResponse)
async def recheck_recovery_job(
    render_job_id: uuid.UUID, request: Request
) -> RecoveryActionResponse:
    settings: AppSettings = request.app.state.settings
    with request.app.state.session_factory() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        try:
            async with ComfyUIClient(
                settings.comfyui_base_url, timeout_sec=settings.comfyui_timeout_sec
            ) as client:
                if job.status is RenderJobStatus.QUEUED:
                    result = await recover_uncertain_submission(session, client, job.id)
                else:
                    result = await recover_known_submission(session, client, job.id)
        except CandidateRecoveryError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        outcome = "UNRESOLVED" if result is None else "RECONCILED"
        with request.app.state.session_factory() as audit_session:
            record_operator_audit(
                audit_session,
                action="recovery_recheck",
                source=request.headers.get("x-h3-source", "DESKTOP"),
                actor_id=request.headers.get("x-h3-actor-id"),
                resource_type="render_job",
                resource_id=str(job.id),
                outcome=outcome,
            )
            audit_session.commit()
        if result is None:
            return RecoveryActionResponse(render_job_id=job.id, outcome=outcome)
        return RecoveryActionResponse(
            render_job_id=job.id, outcome="RECONCILED", backend_state=result.state.value
        )


@router.post("/render-jobs/{render_job_id}/abort", response_model=RecoveryActionResponse)
async def abort_recovery_job(render_job_id: uuid.UUID, request: Request) -> RecoveryActionResponse:
    settings: AppSettings = request.app.state.settings
    with request.app.state.session_factory() as session:
        job = session.get(RenderJob, render_job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="render job does not exist")
        if job.status not in {
            RenderJobStatus.QUEUED,
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
            RenderJobStatus.INTERRUPTED,
        }:
            raise HTTPException(status_code=409, detail="render job is not abortable")
        if job.external_job_id:
            async with ComfyUIClient(
                settings.comfyui_base_url, timeout_sec=settings.comfyui_timeout_sec
            ) as client:
                await client.cancel(job.external_job_id, allow_interrupt_running=False)
        if job.status is not RenderJobStatus.CANCELLED:
            assert_render_job_transition(job.status, RenderJobStatus.CANCELLED)
            assert_candidate_transition(job.candidate.status, CandidateStatus.ABORTED)
            assert_clip_transition(job.candidate.clip.status, ClipStatus.BLOCKED)
            job.status = RenderJobStatus.CANCELLED
            job.candidate.status = CandidateStatus.ABORTED
            job.candidate.clip.status = ClipStatus.BLOCKED
            job.error_code = "ABORTED_BY_OPERATOR"
            job.error_message = "Aborted from Recovery Center"
            metadata = dict(job.output_metadata_json or {})
            metadata["recovery_outcome"] = "ABORTED"
            metadata["recovery_checked_at"] = datetime.utcnow().isoformat()
            job.output_metadata_json = metadata
            session.commit()
            record_operator_audit(
                session,
                action="recovery_abort",
                source=request.headers.get("x-h3-source", "DESKTOP"),
                actor_id=request.headers.get("x-h3-actor-id"),
                resource_type="render_job",
                resource_id=str(job.id),
                outcome="ABORTED",
                detail={"candidate_id": str(job.candidate.id)},
            )
            session.commit()
        return RecoveryActionResponse(render_job_id=job.id, outcome="ABORTED")


@router.post("/production-commands/{command_id}/resume", response_model=ProductionCommandResumeResponse)
async def resume_command(command_id: uuid.UUID, request: Request) -> ProductionCommandResumeResponse:
    """Resume the exact persisted production scope/checkpoint."""

    try:
        result = await resume_production_command(request, command_id)
    except ValueError as exc:
        detail = str(exc)
        code = 404 if detail == "production command does not exist" else 409
        raise HTTPException(status_code=code, detail=detail) from exc
    return ProductionCommandResumeResponse(
        command_id=command_id,
        status=result.status,
        run_id=result.run_id,
        candidate_id=result.candidate_id,
        render_submitted=result.render_submitted,
    )
