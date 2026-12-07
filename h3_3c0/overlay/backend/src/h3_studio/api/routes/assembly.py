from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from h3_studio.db.models import AssemblyRun, Episode
from h3_studio.notifications import enqueue_notification
from h3_studio.production.episode_assembly import EpisodeAssemblyError, run_assembly

router = APIRouter(prefix="/review/episodes/{episode_id}/assembly", tags=["assembly"])


class AssemblyRunResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    episode_id: uuid.UUID
    kind: str
    status: str
    source_snapshot: dict[str, object]
    qc_report: dict[str, object]
    output_path: str | None
    output_sha256: str | None
    output_size_bytes: int | None
    output_duration_sec: float | None
    created_at: datetime
    completed_at: datetime | None


def _response(run: AssemblyRun) -> AssemblyRunResponse:
    return AssemblyRunResponse(
        id=run.id,
        episode_id=run.episode_id,
        kind=run.kind,
        status=run.status,
        source_snapshot=dict(run.source_snapshot_json or {}),
        qc_report=dict(run.qc_report_json or {}),
        output_path=run.output_path,
        output_sha256=run.output_sha256,
        output_size_bytes=run.output_size_bytes,
        output_duration_sec=run.output_duration_sec,
        created_at=run.created_at,
        completed_at=run.completed_at,
    )


def _run(
    request: Request, episode_id: uuid.UUID, kind: Literal["VALIDATION", "PREVIEW", "MASTER"]
) -> AssemblyRunResponse:
    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        try:
            result = run_assembly(session, episode, request.app.state.settings, kind)
        except (EpisodeAssemblyError, OSError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if kind in {"PREVIEW", "MASTER"}:
            succeeded = result.status == "PASSED"
            enqueue_notification(
                session,
                event_key=f"assembly-{result.id}",
                event_type="ASSEMBLY_COMPLETE" if succeeded else "ASSEMBLY_FAILED",
                severity="INFO" if succeeded else "ERROR",
                title=(
                    f"Episode {kind.lower()} ready"
                    if succeeded
                    else f"Episode {kind.lower()} failed"
                ),
                body=(
                    f"Episode {episode.episode_number} {kind.lower()} export is ready."
                    if succeeded
                    else (
                        f"Episode {episode.episode_number} {kind.lower()} export failed; "
                        "inspect Assembly."
                    )
                ),
                target={
                    "episode_id": str(episode.id),
                    "assembly_run_id": str(result.id),
                },
                channels=("desktop", "discord"),
                project_id=episode.project_id,
                episode_id=episode.id,
            )
        session.commit()
        return _response(result)


@router.get("/status", response_model=list[AssemblyRunResponse])
def assembly_status(episode_id: uuid.UUID, request: Request) -> list[AssemblyRunResponse]:
    with request.app.state.session_factory() as session:
        if session.get(Episode, episode_id) is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        runs = session.scalars(
            select(AssemblyRun)
            .where(AssemblyRun.episode_id == episode_id)
            .order_by(AssemblyRun.created_at.desc())
        ).all()
        return [_response(run) for run in runs]


@router.post("/validate", response_model=AssemblyRunResponse, status_code=status.HTTP_201_CREATED)
def validate_assembly(episode_id: uuid.UUID, request: Request) -> AssemblyRunResponse:
    return _run(request, episode_id, "VALIDATION")


@router.post("/preview", response_model=AssemblyRunResponse, status_code=status.HTTP_201_CREATED)
def create_preview(episode_id: uuid.UUID, request: Request) -> AssemblyRunResponse:
    return _run(request, episode_id, "PREVIEW")


@router.post("/master", response_model=AssemblyRunResponse, status_code=status.HTTP_201_CREATED)
def create_master(episode_id: uuid.UUID, request: Request) -> AssemblyRunResponse:
    return _run(request, episode_id, "MASTER")


@router.get("/runs/{run_id}", response_model=AssemblyRunResponse)
def get_assembly_run(
    episode_id: uuid.UUID, run_id: uuid.UUID, request: Request
) -> AssemblyRunResponse:
    with request.app.state.session_factory() as session:
        run = session.get(AssemblyRun, run_id)
        if run is None or run.episode_id != episode_id:
            raise HTTPException(status_code=404, detail="assembly run does not exist")
        return _response(run)


@router.get("/runs/{run_id}/download")
def download_assembly(run_id: uuid.UUID, episode_id: uuid.UUID, request: Request) -> FileResponse:
    settings = request.app.state.settings
    with request.app.state.session_factory() as session:
        run = session.get(AssemblyRun, run_id)
        if run is None or run.episode_id != episode_id or not run.output_path:
            raise HTTPException(status_code=404, detail="assembly output does not exist")
        path = Path(run.output_path).resolve()
        if not path.is_relative_to(settings.resolved_episode_export_root) or not path.is_file():
            raise HTTPException(status_code=404, detail="assembly output is missing")
    return FileResponse(path, media_type="video/mp4", filename=path.name)
