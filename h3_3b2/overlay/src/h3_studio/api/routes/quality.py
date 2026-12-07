from __future__ import annotations

import uuid
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.models import Candidate, QCJob
from h3_studio.production.automatic_qc import evaluate_candidate
from h3_studio.production.qc_jobs import DEFAULT_ADAPTERS, enqueue_qc_job
from h3_studio.qc.capabilities import list_adapter_capabilities

router = APIRouter(prefix="/quality", tags=["quality"])


class CandidateQCResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: uuid.UUID
    status: str
    passed: bool
    score: float
    critical_failures: list[str]
    warnings: list[str]
    metrics: dict[str, Any]
    speaker_check: dict[str, Any]
    evaluated_at: str


class QCJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    adapters: list[str] = Field(default_factory=lambda: list(DEFAULT_ADAPTERS))
    idempotency_key: str | None = None


class QCJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: uuid.UUID
    candidate_id: uuid.UUID
    status: str
    retry_count: int
    error_message: str | None
    result: dict[str, Any]


def _factory(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.session_factory)


@router.get("/adapters", response_model=list[dict[str, Any]])
def get_adapter_capabilities(request: Request) -> list[dict[str, Any]]:
    with _factory(request)() as session:
        return [item.as_dict() for item in list_adapter_capabilities(session)]


@router.post("/candidates/{candidate_id}/evaluate", response_model=CandidateQCResponse)
def evaluate_candidate_qc(candidate_id: uuid.UUID, request: Request) -> CandidateQCResponse:
    with _factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        report = evaluate_candidate(
            candidate,
            request.app.state.settings.resolved_comfyui_output_root,
        )
        candidate.qc_review_json = {
            **report,
            "quality_gate": candidate.qc_review_json.get("quality_gate", {}),
        }
        session.commit()
        return CandidateQCResponse(candidate_id=candidate.id, **report)


@router.post(
    "/candidates/{candidate_id}/evaluate-full", response_model=QCJobResponse, status_code=202
)
def create_qc_job(
    candidate_id: uuid.UUID, payload: QCJobRequest, request: Request
) -> QCJobResponse:
    if not payload.adapters:
        raise HTTPException(status_code=400, detail="at least one adapter is required")
    with _factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        job = enqueue_qc_job(
            session,
            candidate,
            adapters=tuple(dict.fromkeys(payload.adapters)),
            idempotency_key=payload.idempotency_key,
        )
        session.commit()
        return QCJobResponse(
            id=job.id,
            candidate_id=job.candidate_id,
            status=job.status,
            retry_count=job.retry_count,
            error_message=job.error_message,
            result=dict(job.result_json or {}),
        )


@router.get("/jobs/{job_id}", response_model=QCJobResponse)
def get_qc_job(job_id: uuid.UUID, request: Request) -> QCJobResponse:
    with _factory(request)() as session:
        job = session.get(QCJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="QC job does not exist")
        return QCJobResponse(
            id=job.id,
            candidate_id=job.candidate_id,
            status=job.status,
            retry_count=job.retry_count,
            error_message=job.error_message,
            result=dict(job.result_json or {}),
        )
