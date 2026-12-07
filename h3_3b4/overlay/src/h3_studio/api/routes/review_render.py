from __future__ import annotations

import uuid
from typing import NoReturn

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import AppSettings
from h3_studio.db.models import RenderJob
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import ComfyUIError
from h3_studio.integrations.comfyui.types import JobState
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    sync_candidate_generation,
)
from h3_studio.production.render_worker import (
    process_render_cycle,
    submit_queued_render_jobs,
    sync_active_render_jobs,
)

router = APIRouter(
    prefix="/review/render-jobs",
    tags=["review"],
)


class RenderJobSyncResponse(BaseModel):
    render_job_id: uuid.UUID
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    backend_state: JobState | None
    render_job_status: RenderJobStatus
    candidate_status: CandidateStatus
    clip_status: ClipStatus
    progress: float
    external_job_id: str | None
    queue_number: int | float | None
    error_code: str | None
    error_message: str | None
    terminal: bool


class RenderWorkerResponse(BaseModel):
    scanned: int
    submitted: int
    failed: int
    candidate_ids: tuple[uuid.UUID, ...]


class RenderSyncWorkerItem(BaseModel):
    render_job_id: uuid.UUID
    candidate_id: uuid.UUID
    backend_state: JobState | None
    render_job_status: RenderJobStatus
    failed: bool
    error_message: str | None


class RenderSyncWorkerResponse(BaseModel):
    scanned: int
    synchronized: int
    failed: int
    items: tuple[RenderSyncWorkerItem, ...]


class RenderCycleResponse(BaseModel):
    submitted: tuple[uuid.UUID, ...]
    submission_scanned: int
    submission_failed: int
    synchronization_scanned: int
    synchronized: int
    synchronization_failed: int
    items: tuple[RenderSyncWorkerItem, ...]


_TERMINAL_RENDER_STATUSES = {
    RenderJobStatus.SUCCEEDED,
    RenderJobStatus.FAILED,
    RenderJobStatus.CANCELLED,
    RenderJobStatus.INTERRUPTED,
}


def _session_factory(
    request: Request,
) -> sessionmaker[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory

    return factory


def _stored_backend_state(
    render_job: RenderJob,
) -> JobState | None:
    metadata = dict(render_job.output_metadata_json or {})

    raw = metadata.get("last_backend_state")

    if not isinstance(raw, str):
        return None

    try:
        return JobState(raw)
    except ValueError:
        return None


def _response(
    render_job: RenderJob,
    *,
    backend_state: JobState | None,
    queue_number: int | float | None = None,
) -> RenderJobSyncResponse:
    candidate = render_job.candidate
    clip = candidate.clip

    return RenderJobSyncResponse(
        render_job_id=render_job.id,
        candidate_id=candidate.id,
        clip_id=clip.id,
        backend_state=backend_state,
        render_job_status=render_job.status,
        candidate_status=candidate.status,
        clip_status=clip.status,
        progress=render_job.progress,
        external_job_id=render_job.external_job_id,
        queue_number=queue_number,
        error_code=render_job.error_code,
        error_message=render_job.error_message,
        terminal=(render_job.status in _TERMINAL_RENDER_STATUSES),
    )


def _raise_generation_http_error(
    exc: CandidateGenerationError,
) -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=exc.detail() if exc.code else str(exc),
    ) from exc


@router.post(
    "/{render_job_id}/sync",
    response_model=RenderJobSyncResponse,
)
async def sync_review_render_job(
    render_job_id: uuid.UUID,
    request: Request,
) -> RenderJobSyncResponse:
    factory = _session_factory(request)
    settings: AppSettings = request.app.state.settings

    with factory() as session:
        render_job = session.get(
            RenderJob,
            render_job_id,
        )

        if render_job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="render job does not exist",
            )

        if render_job.status in _TERMINAL_RENDER_STATUSES:
            return _response(
                render_job,
                backend_state=_stored_backend_state(render_job),
            )

        if render_job.error_code == "SUBMISSION_UNCERTAIN":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=("render job submission outcome is uncertain; recovery is required"),
            )

        if render_job.status not in {
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "render job must be SUBMITTED or "
                    "RUNNING before synchronization; "
                    f"found {render_job.status.value}"
                ),
            )

        if not render_job.external_job_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=("render job has no external ComfyUI job id"),
            )

        try:
            async with ComfyUIClient(
                settings.comfyui_base_url,
                timeout_sec=(settings.comfyui_timeout_sec),
            ) as client:
                result = await sync_candidate_generation(
                    session,
                    client,
                    render_job.id,
                    output_root=settings.resolved_comfyui_output_root,
                    evidence_root=settings.resolved_project_root / "candidate_evidence",
                )
        except CandidateGenerationError as exc:
            _raise_generation_http_error(exc)
        except ComfyUIError as exc:
            raise HTTPException(
                status_code=(status.HTTP_503_SERVICE_UNAVAILABLE),
                detail=("ComfyUI render synchronization is unavailable"),
            ) from exc

        return _response(
            render_job,
            backend_state=result.state,
            queue_number=result.queue_number,
        )


@router.post("/process-queued", response_model=RenderWorkerResponse)
async def process_queued_render_jobs(request: Request) -> RenderWorkerResponse:
    """Submit at most one durable queued Candidate per explicit worker tick."""

    settings: AppSettings = request.app.state.settings
    try:
        async with ComfyUIClient(
            settings.comfyui_base_url,
            timeout_sec=settings.comfyui_timeout_sec,
        ) as client:
            summary = await submit_queued_render_jobs(
                _session_factory(request),
                client,
            )
    except ComfyUIError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ComfyUI render worker is unavailable",
        ) from exc
    return RenderWorkerResponse(
        scanned=summary.scanned,
        submitted=summary.submitted,
        failed=summary.failed,
        candidate_ids=summary.candidate_ids,
    )


@router.post("/sync-active", response_model=RenderSyncWorkerResponse)
async def sync_active_render_jobs_worker(
    request: Request,
) -> RenderSyncWorkerResponse:
    """Synchronize a bounded batch of active jobs for polling workers."""

    settings: AppSettings = request.app.state.settings
    try:
        async with ComfyUIClient(
            settings.comfyui_base_url,
            timeout_sec=settings.comfyui_timeout_sec,
        ) as client:
            summary = await sync_active_render_jobs(
                _session_factory(request),
                client,
                output_root=settings.resolved_comfyui_output_root,
                evidence_root=settings.resolved_project_root / "candidate_evidence",
            )
    except ComfyUIError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ComfyUI render synchronization is unavailable",
        ) from exc

    return RenderSyncWorkerResponse(
        scanned=summary.scanned,
        synchronized=summary.synchronized,
        failed=summary.failed,
        items=tuple(
            RenderSyncWorkerItem(
                render_job_id=item.render_job_id,
                candidate_id=item.candidate_id,
                backend_state=item.result.state if item.result else None,
                render_job_status=item.render_job_status,
                failed=item.failed,
                error_message=item.error_message,
            )
            for item in summary.items
        ),
    )


@router.post("/process-cycle", response_model=RenderCycleResponse)
async def process_render_cycle_worker(request: Request) -> RenderCycleResponse:
    """Submit one queued job and synchronize active jobs in one safe tick."""

    settings: AppSettings = request.app.state.settings
    try:
        async with ComfyUIClient(
            settings.comfyui_base_url,
            timeout_sec=settings.comfyui_timeout_sec,
        ) as client:
            summary = await process_render_cycle(
                _session_factory(request),
                client,
                output_root=settings.resolved_comfyui_output_root,
                evidence_root=settings.resolved_project_root / "candidate_evidence",
            )
    except ComfyUIError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ComfyUI render cycle is unavailable",
        ) from exc

    return RenderCycleResponse(
        submitted=summary.submission.candidate_ids,
        submission_scanned=summary.submission.scanned,
        submission_failed=summary.submission.failed,
        synchronization_scanned=summary.synchronization.scanned,
        synchronized=summary.synchronization.synchronized,
        synchronization_failed=summary.synchronization.failed,
        items=tuple(
            RenderSyncWorkerItem(
                render_job_id=item.render_job_id,
                candidate_id=item.candidate_id,
                backend_state=item.result.state if item.result else None,
                render_job_status=item.render_job_status,
                failed=item.failed,
                error_message=item.error_message,
            )
            for item in summary.synchronization.items
        ),
    )
