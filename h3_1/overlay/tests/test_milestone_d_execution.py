from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.models import Candidate, Clip, Episode, ProductionCommand, Project, RenderJob
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus, RenderJobStatus
from h3_studio.production.continuous_production import recover_production_commands
from h3_studio.production.production_context import build_production_context


def test_recover_production_commands_sweeps_stale_pending_and_running(
    settings: AppSettings, session: Session
) -> None:
    project = Project(id=uuid.uuid4(), name="Milestone D Project", slug="milestone-d-project")
    episode = Episode(
        id=uuid.uuid4(),
        project_id=project.id,
        episode_number=1,
        title="Episode 1",
        production_status=ProductionStatus.IDLE,
    )
    session.add_all([project, episode])
    session.flush()

    old_time = datetime.now(UTC) - timedelta(hours=2)

    cmd_pending = ProductionCommand(
        id=uuid.uuid4(),
        episode_id=episode.id,
        command_type="PRODUCE_NEXT_CANDIDATE",
        idempotency_key=str(uuid.uuid4()),
        source="TEST",
        status="PENDING",
        created_at=old_time,
        updated_at=old_time,
        heartbeat_at=None,
        claimed_at=None,
    )
    cmd_running = ProductionCommand(
        id=uuid.uuid4(),
        episode_id=episode.id,
        command_type="PRODUCE_NEXT_CANDIDATE",
        idempotency_key=str(uuid.uuid4()),
        source="TEST",
        status="RUNNING",
        created_at=old_time,
        updated_at=old_time,
        heartbeat_at=old_time,
        claimed_at=old_time,
    )
    session.add_all([cmd_pending, cmd_running])
    episode.active_production_command_id = cmd_running.id
    session.commit()

    recovered_count = recover_production_commands(session, lease_timeout_sec=300)
    assert recovered_count >= 2

    session.refresh(cmd_pending)
    session.refresh(cmd_running)
    session.refresh(episode)

    assert cmd_pending.status == "RECOVERABLE"
    assert cmd_running.status == "RECOVERABLE"
    assert episode.active_production_command_id is None


def test_production_context_has_active_work_accurate(
    settings: AppSettings, session: Session
) -> None:
    project = Project(id=uuid.uuid4(), name="Active Work Project", slug="active-work-project")
    episode = Episode(
        id=uuid.uuid4(),
        project_id=project.id,
        episode_number=1,
        title="Episode 1",
        production_status=ProductionStatus.IDLE,
    )
    clip = Clip(
        id=uuid.uuid4(),
        episode_id=episode.id,
        clip_index=1,
        status=ClipStatus.PLANNED,
    )
    session.add_all([project, episode, clip])
    session.commit()

    # Case 1: Idle episode has no active work
    ctx_idle = build_production_context(session, episode.id, application_settings=settings)
    assert ctx_idle["has_active_work"] is False
    assert ctx_idle["active_work_detail"]["kind"] is None

    # Case 2: Episode with running RenderJob has active work
    candidate = Candidate(
        id=uuid.uuid4(),
        clip_id=clip.id,
        candidate_number=1,
        status=CandidateStatus.GENERATING,
    )
    render_job = RenderJob(
        id=uuid.uuid4(),
        candidate_id=candidate.id,
        backend_key="comfyui",
        status=RenderJobStatus.RUNNING,
    )
    session.add_all([candidate, render_job])
    session.commit()

    ctx_active = build_production_context(session, episode.id, application_settings=settings)
    assert ctx_active["has_active_work"] is True
    assert ctx_active["active_work_detail"] is not None
    assert ctx_active["active_work_detail"]["kind"] == "RENDER"
    assert ctx_active["primary_action"] == "PRODUCTION_RUNNING"
