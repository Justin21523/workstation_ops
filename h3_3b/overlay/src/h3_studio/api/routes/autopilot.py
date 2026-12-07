from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.models import Episode, ProductionQualityRun
from h3_studio.production.autopilot import read_autopilot_config
from h3_studio.production.qc_policy import QC_POLICY_VERSION, AutopilotMode, QCPolicyProfile

router = APIRouter(prefix="/production/episodes", tags=["autopilot"])


class AutopilotUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool
    mode: AutopilotMode = AutopilotMode.QC_ONLY
    policy_profile: QCPolicyProfile = QCPolicyProfile.STRICT_ACCEPTANCE
    auto_confirm_events: bool = False
    allow_warnings: bool = True
    max_consecutive_rejections: int = Field(default=3, ge=1, le=20)
    max_decisions: int = Field(default=20, ge=1, le=200)
    max_total_retries: int = Field(default=12, ge=0, le=200)
    poll_interval_sec: float = Field(default=3.0, ge=1.0, le=60.0)
    project_id: uuid.UUID | None = None


class AutopilotResponse(BaseModel):
    episode_id: uuid.UUID
    project_id: uuid.UUID
    enabled: bool
    mode: AutopilotMode
    policy_profile: QCPolicyProfile
    policy_version: str
    auto_confirm_events: bool
    allow_warnings: bool
    max_consecutive_rejections: int
    max_decisions: int
    max_total_retries: int
    poll_interval_sec: float
    paused: bool
    pause_reason: str | None = None
    active_run_id: uuid.UUID | None = None
    active_run_status: str | None = None
    active_run_metrics: dict[str, Any] = Field(default_factory=dict)


def _response(session: Session, episode: Episode) -> AutopilotResponse:
    config = read_autopilot_config(episode)
    raw: dict[str, Any] = dict((episode.settings_json or {}).get("autopilot") or {})
    active_run = session.scalar(
        select(ProductionQualityRun)
        .where(
            ProductionQualityRun.episode_id == episode.id,
        )
        .order_by(ProductionQualityRun.created_at.desc())
    )
    return AutopilotResponse(
        episode_id=episode.id,
        project_id=episode.project_id,
        enabled=config.enabled and not bool(raw.get("paused")),
        mode=config.mode,
        policy_profile=config.policy_profile,
        policy_version=QC_POLICY_VERSION,
        auto_confirm_events=config.auto_confirm_events,
        allow_warnings=config.allow_warnings,
        max_consecutive_rejections=config.max_consecutive_rejections,
        max_decisions=config.max_decisions,
        max_total_retries=config.max_total_retries,
        poll_interval_sec=config.poll_interval_sec,
        paused=bool(raw.get("paused")),
        pause_reason=str(raw["pause_reason"]) if raw.get("pause_reason") else None,
        active_run_id=active_run.id if active_run is not None else None,
        active_run_status=active_run.status if active_run is not None else None,
        active_run_metrics=dict(active_run.metrics_json or {}) if active_run is not None else {},
    )


@router.get("/{episode_id}/autopilot", response_model=AutopilotResponse)
def get_autopilot(episode_id: uuid.UUID, request: Request) -> AutopilotResponse:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        return _response(session, episode)


@router.post("/{episode_id}/autopilot", response_model=AutopilotResponse)
def update_autopilot(
    episode_id: uuid.UUID,
    payload: AutopilotUpdateRequest,
    request: Request,
) -> AutopilotResponse:
    """Enable or pause unattended QC decisions for exactly one Episode.

    This setting is stored in the Episode scope, so a GUI project/episode
    selection cannot redirect an already-created production command.
    """
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        if payload.project_id is not None and payload.project_id != episode.project_id:
            raise HTTPException(status_code=409, detail="PROJECT_EPISODE_SCOPE_MISMATCH")
        if payload.mode is AutopilotMode.AUTONOMOUS_PRODUCTION:
            raise HTTPException(status_code=409, detail="AUTONOMOUS_PRODUCTION_REQUIRES_SEPARATE_ENABLEMENT")
        settings = dict(episode.settings_json or {})
        current = dict(settings.get("autopilot") or {})
        current.update(
            {
                "enabled": payload.enabled and payload.mode is not AutopilotMode.OFF,
                "mode": payload.mode.value,
                "policy_profile": payload.policy_profile.value,
                "auto_confirm_events": False,
                "allow_warnings": payload.allow_warnings,
                "max_consecutive_rejections": payload.max_consecutive_rejections,
                "max_decisions": payload.max_decisions,
                "max_total_retries": payload.max_total_retries,
                "poll_interval_sec": payload.poll_interval_sec,
                "paused": False,
                "pause_reason": None,
            }
        )
        settings["autopilot"] = current
        episode.settings_json = settings
        session.commit()
        session.refresh(episode)
        return _response(session, episode)


@router.post("/{episode_id}/autopilot/stop", response_model=AutopilotResponse)
def stop_autopilot(
    episode_id: uuid.UUID,
    payload: dict[str, str],
    request: Request,
) -> AutopilotResponse:
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        reason = str(payload.get("reason") or "USER_STOP")
        settings = dict(episode.settings_json or {})
        current = dict(settings.get("autopilot") or {})
        current.update({"enabled": False, "paused": True, "pause_reason": reason})
        settings["autopilot"] = current
        episode.settings_json = settings
        active_runs = list(
            session.scalars(
                select(ProductionQualityRun).where(
                    ProductionQualityRun.episode_id == episode.id,
                    ProductionQualityRun.status == "RUNNING",
                )
            )
        )
        for run in active_runs:
            run.status = "STOPPED"
            run.stop_reason = reason
        session.commit()
        session.refresh(episode)
        return _response(session, episode)


__all__ = ["router"]
