from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from h3_studio.db.models import ModelArtifact
from h3_studio.production.model_registry import register_models, verify_model
from h3_studio.qc.contracts import QCInferenceRequest
from h3_studio.qc.worker import _run_inference

router = APIRouter(prefix="/models", tags=["models"])


class ModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: uuid.UUID
    canonical_path: str
    display_name: str
    category: str
    capabilities: list[str]
    revision: str
    checksum: str | None
    size_bytes: int | None
    status: str
    verification_error: str | None
    metadata: dict[str, Any]
    last_verified_at: datetime | None


def _response(item: ModelArtifact) -> ModelResponse:
    return ModelResponse(
        id=item.id,
        canonical_path=item.canonical_path,
        display_name=item.display_name,
        category=item.category,
        capabilities=[str(value) for value in item.capabilities_json],
        revision=item.revision,
        checksum=item.checksum,
        size_bytes=item.size_bytes,
        status=item.status,
        verification_error=item.verification_error,
        metadata=dict(item.metadata_json or {}),
        last_verified_at=item.last_verified_at,
    )


@router.get("", response_model=list[ModelResponse])
def list_models(
    request: Request,
    capability: str | None = None,
    status: str | None = None,
) -> list[ModelResponse]:
    with request.app.state.session_factory() as session:
        query = select(ModelArtifact).order_by(ModelArtifact.category, ModelArtifact.display_name)
        if status:
            query = query.where(ModelArtifact.status == status.upper())
        items = list(session.scalars(query).all())
        if capability:
            wanted = capability.upper()
            items = [item for item in items if wanted in item.capabilities_json]
        return [_response(item) for item in items]


@router.post("/scan", response_model=dict[str, Any])
def scan_models(request: Request) -> dict[str, Any]:
    root: Path = request.app.state.settings.model_root.expanduser().resolve()
    with request.app.state.session_factory() as session:
        items = register_models(session, root)
        session.commit()
        return {
            "root": root.as_posix(),
            "discovered": len(items),
            "scan_completed_at": datetime.now(UTC).isoformat(),
        }


@router.get("/{model_id}", response_model=ModelResponse)
def get_model(model_id: uuid.UUID, request: Request) -> ModelResponse:
    with request.app.state.session_factory() as session:
        item = session.get(ModelArtifact, model_id)
        if item is None:
            raise HTTPException(status_code=404, detail="model does not exist")
        return _response(item)


@router.post("/{model_id}/verify", response_model=ModelResponse)
def verify_registered_model(model_id: uuid.UUID, request: Request) -> ModelResponse:
    with request.app.state.session_factory() as session:
        item = session.get(ModelArtifact, model_id)
        if item is None:
            raise HTTPException(status_code=404, detail="model does not exist")
        verify_model(session, item)
        session.commit()
        return _response(item)


@router.post("/{model_id}/load-test", response_model=ModelResponse)
async def load_test_model(model_id: uuid.UUID, request: Request, adapter_id: str) -> ModelResponse:
    with request.app.state.session_factory() as session:
        item = session.get(ModelArtifact, model_id)
        if item is None:
            raise HTTPException(status_code=404, detail="model does not exist")
        result = await _run_inference(
            request.app.state.settings,
            QCInferenceRequest(
                adapter_id=adapter_id,
                video_path="/dev/null",
                model_path=item.canonical_path,
                payload={"operation": "load_test"},
            ),
        )
        if result.get("status") == "AVAILABLE":
            item.status = "AVAILABLE"
            item.verification_error = None
        else:
            item.status = "UNAVAILABLE"
            item.verification_error = str(result.get("error", "model load test failed"))[:500]
        session.commit()
        return _response(item)


class ModelRegisterRequest(BaseModel):
    canonical_path: str
    display_name: str | None = None
    category: str
    checksum: str | None = None
    size_bytes: int | None = None


@router.post("", response_model=ModelResponse)
def register_manual_model(payload: ModelRegisterRequest, request: Request) -> ModelResponse:
    path = Path(payload.canonical_path).expanduser().resolve()
    if not path.is_file():
        raise HTTPException(
            status_code=400, detail="Specified model file does not exist on filesystem."
        )

    with request.app.state.session_factory() as session:
        existing = session.scalar(
            select(ModelArtifact).where(ModelArtifact.canonical_path == path.as_posix())
        )
        if existing is not None:
            raise HTTPException(status_code=409, detail="Model already registered.")

        display_name = payload.display_name or path.name
        size_bytes = payload.size_bytes or path.stat().st_size

        artifact = ModelArtifact(
            canonical_path=path.as_posix(),
            display_name=display_name,
            category=payload.category,
            capabilities_json=[payload.category],
            revision=path.parent.name or "filesystem",
            checksum=payload.checksum,
            size_bytes=size_bytes,
            status="AVAILABLE",
            metadata_json={"registered_manually": True},
        )
        session.add(artifact)
        session.commit()
        return _response(artifact)


@router.delete("/{model_id}", response_model=dict[str, Any])
def delete_model_registry_entry(model_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(ModelArtifact, model_id)
        if item is None:
            raise HTTPException(status_code=404, detail="model does not exist")
        session.delete(item)
        session.commit()
        return {
            "status": "SUCCESS",
            "detail": "Model registry entry removed. Local file remains untouched.",
        }
