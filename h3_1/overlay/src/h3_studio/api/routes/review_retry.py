from __future__ import annotations

import secrets
import uuid
from typing import NoReturn

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import AppSettings
from h3_studio.db.models import Candidate
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RenderJobStatus,
    RetryAction,
)
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import (
    ComfyUIError,
    ComfyUISubmissionRejected,
)
from h3_studio.production.candidate_generation import (
    queue_prepared_candidate_generation,
    submit_prepared_candidate_generation,
)
from h3_studio.production.candidate_retry import (
    CandidateRerollError,
    CandidateRerollRequest,
    InfrastructureRetryRequest,
    prepare_candidate_reroll,
    prepare_infrastructure_retry,
)
from h3_studio.workflows.errors import (
    WorkflowInjectionError,
    WorkflowLoadError,
    WorkflowManifestError,
)
from h3_studio.workflows.injector import WorkflowInjector
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry

router = APIRouter(
    prefix="/review/candidates",
    tags=["review"],
)


class InfrastructureRetryActionResponse(BaseModel):
    retry_type: str = "INFRASTRUCTURE_RETRY"
    failed_candidate_id: uuid.UUID
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    candidate_number: int
    seed: int
    candidate_status: CandidateStatus
    clip_status: ClipStatus
    render_job_id: uuid.UUID
    render_job_status: RenderJobStatus
    external_job_id: str | None
    canonical_candidate_id: uuid.UUID | None


class CandidateRerollActionResponse(BaseModel):
    parent_candidate_id: uuid.UUID
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    candidate_number: int
    seed: int
    retry_action: RetryAction
    candidate_status: CandidateStatus
    clip_status: ClipStatus
    render_job_id: uuid.UUID
    render_job_status: RenderJobStatus
    external_job_id: str | None
    canonical_candidate_id: uuid.UUID | None


def _session_factory(
    request: Request,
) -> sessionmaker[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory

    return factory


def _workflow_injector(
    settings: AppSettings,
) -> WorkflowInjector:
    return WorkflowInjector(
        WorkflowTemplateLoader(settings.resolved_workflow_template_root),
        ManifestRegistry.load_builtin(),
    )


def _new_reroll_seed(
    parent_seed: int | None,
) -> int:
    for _attempt in range(16):
        seed = secrets.randbelow(2**63)

        if seed != parent_seed:
            return seed

    raise RuntimeError("could not generate a distinct reroll seed")


def _raise_reroll_http_error(
    exc: CandidateRerollError,
) -> NoReturn:
    detail = str(exc)

    if detail in ("parent candidate does not exist", "failed candidate does not exist"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail,
        ) from exc

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=detail,
    ) from exc


@router.post(
    "/{candidate_id}/reroll",
    response_model=CandidateRerollActionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reroll_review_candidate(
    candidate_id: uuid.UUID,
    request: Request,
) -> CandidateRerollActionResponse:
    factory = _session_factory(request)
    settings: AppSettings = request.app.state.settings

    with factory() as session:
        parent = session.get(
            Candidate,
            candidate_id,
        )

        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="parent candidate does not exist",
            )

        seed = _new_reroll_seed(
            parent.seed,
        )

        try:
            prepared = prepare_candidate_reroll(
                session,
                _workflow_injector(settings),
                CandidateRerollRequest(
                    parent_candidate_id=parent.id,
                    seed=seed,
                ),
            )
        except CandidateRerollError as exc:
            _raise_reroll_http_error(exc)
        except (
            WorkflowInjectionError,
            WorkflowLoadError,
            WorkflowManifestError,
        ) as exc:
            raise HTTPException(
                status_code=(status.HTTP_500_INTERNAL_SERVER_ERROR),
                detail="reroll workflow preparation failed",
            ) from exc

        try:
            queue_prepared_candidate_generation(session, prepared.candidate.id)
            async with ComfyUIClient(
                settings.comfyui_base_url,
                timeout_sec=settings.comfyui_timeout_sec,
            ) as client:
                await submit_prepared_candidate_generation(
                    session,
                    client,
                    prepared,
                    comfyui_root=settings.resolved_h3_compatibility_root,
                )
        except ComfyUISubmissionRejected as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=("ComfyUI rejected reroll submission"),
            ) from exc
        except ComfyUIError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=("ComfyUI reroll submission is unavailable or uncertain"),
            ) from exc

        candidate = prepared.candidate
        render_job = prepared.render_job
        clip = candidate.clip

        return CandidateRerollActionResponse(
            parent_candidate_id=parent.id,
            candidate_id=candidate.id,
            clip_id=clip.id,
            candidate_number=candidate.candidate_number,
            seed=seed,
            retry_action=RetryAction.REROLL,
            candidate_status=candidate.status,
            clip_status=clip.status,
            render_job_id=render_job.id,
            render_job_status=render_job.status,
            external_job_id=render_job.external_job_id,
            canonical_candidate_id=(clip.canonical_candidate_id),
        )


@router.post(
    "/{candidate_id}/infrastructure-retry",
    response_model=InfrastructureRetryActionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def infrastructure_retry_candidate(
    candidate_id: uuid.UUID,
    request: Request,
) -> InfrastructureRetryActionResponse:
    """Retry a FAILED execution attempt without any creative re-planning.

    Distinct from /reroll: the same seed, frozen prompt, and reference/
    workflow authority are reused exactly (production/candidate_retry.py::
    prepare_infrastructure_retry is the sole authority for this contract).
    Only applicable to a Candidate whose failure was an infrastructure/
    execution failure (status FAILED, no output artifacts, only FAILED
    render attempts) -- never a creative REJECTED Candidate, which belongs
    to /reroll or /rewrite instead.
    """
    factory = _session_factory(request)
    settings: AppSettings = request.app.state.settings

    with factory() as session:
        parent = session.get(Candidate, candidate_id)

        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="failed candidate does not exist",
            )

        try:
            prepared = prepare_infrastructure_retry(
                session,
                _workflow_injector(settings),
                InfrastructureRetryRequest(failed_candidate_id=parent.id),
                input_root=settings.comfyui_input_root,
            )
        except CandidateRerollError as exc:
            _raise_reroll_http_error(exc)
        except (
            WorkflowInjectionError,
            WorkflowLoadError,
            WorkflowManifestError,
        ) as exc:
            raise HTTPException(
                status_code=(status.HTTP_500_INTERNAL_SERVER_ERROR),
                detail="infrastructure retry workflow preparation failed",
            ) from exc

        try:
            queue_prepared_candidate_generation(session, prepared.candidate.id)
            async with ComfyUIClient(
                settings.comfyui_base_url,
                timeout_sec=settings.comfyui_timeout_sec,
            ) as client:
                await submit_prepared_candidate_generation(
                    session,
                    client,
                    prepared,
                    comfyui_root=settings.resolved_h3_compatibility_root,
                )
        except ComfyUISubmissionRejected as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=("ComfyUI rejected infrastructure retry submission"),
            ) from exc
        except ComfyUIError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=("ComfyUI infrastructure retry submission is unavailable or uncertain"),
            ) from exc

        from h3_studio.notifications import update_candidate_review_lifecycle

        update_candidate_review_lifecycle(
            session,
            parent,
            status_text="RETRYING EXECUTION",
            source="STUDIO",
            body=f"Clip {parent.clip.clip_index}, Candidate {parent.candidate_number} infrastructure retry initiated via Studio.",
        )
        session.commit()

        candidate = prepared.candidate
        render_job = prepared.render_job
        clip = candidate.clip

        return InfrastructureRetryActionResponse(
            failed_candidate_id=parent.id,
            candidate_id=candidate.id,
            clip_id=clip.id,
            candidate_number=candidate.candidate_number,
            seed=candidate.seed,
            candidate_status=candidate.status,
            clip_status=clip.status,
            render_job_id=render_job.id,
            render_job_status=render_job.status,
            external_job_id=render_job.external_job_id,
            canonical_candidate_id=(clip.canonical_candidate_id),
        )
