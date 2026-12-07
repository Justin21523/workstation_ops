"""Safe, auditable cleanup of generated production transactions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    PipelineRun,
    PipelineRunEvent,
    PlanningRevision,
    QCJob,
    QCJobEvent,
    RenderJob,
    StoryLedgerEntry,
)


class ProductionCleanupError(ValueError):
    """Raised when cleanup would cross an authored/canonical boundary."""


@dataclass(frozen=True, slots=True)
class ProductionCleanupReport:
    episode_id: uuid.UUID
    clip_ids: tuple[uuid.UUID, ...]
    candidate_ids: tuple[uuid.UUID, ...]
    render_job_ids: tuple[uuid.UUID, ...]
    pipeline_run_ids: tuple[uuid.UUID, ...]
    planning_revision_ids: tuple[uuid.UUID, ...]
    qc_job_ids: tuple[uuid.UUID, ...]
    executed: bool


def inspect_episode_production(session: Session, episode_id: uuid.UUID) -> ProductionCleanupReport:
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise ProductionCleanupError("episode does not exist")

    clips = list(session.scalars(select(Clip).where(Clip.episode_id == episode_id)))
    clip_ids = tuple(item.id for item in clips)
    candidates = (
        list(session.scalars(select(Candidate).where(Candidate.clip_id.in_(clip_ids))))
        if clip_ids
        else []
    )
    candidate_ids = tuple(item.id for item in candidates)
    jobs = (
        list(session.scalars(select(RenderJob).where(RenderJob.candidate_id.in_(candidate_ids))))
        if candidate_ids
        else []
    )
    runs = list(session.scalars(select(PipelineRun).where(PipelineRun.episode_id == episode_id)))
    revisions = list(
        session.scalars(select(PlanningRevision).where(PlanningRevision.episode_id == episode_id))
    )
    qc_jobs = (
        list(session.scalars(select(QCJob).where(QCJob.candidate_id.in_(candidate_ids))))
        if candidate_ids
        else []
    )
    approved = [
        candidate
        for candidate in candidates
        if candidate.status.value == "APPROVED" or candidate.approved_at is not None
    ]
    ledger_count = session.scalar(
        select(StoryLedgerEntry.id).where(StoryLedgerEntry.episode_id == episode_id).limit(1)
    )
    if approved or ledger_count is not None or episode.last_canonical_clip_id is not None:
        raise ProductionCleanupError(
            "refusing cleanup because approved/canonical production authority exists"
        )
    active_jobs = [
        job
        for job in jobs
        if job.status.value in {"QUEUED", "SUBMITTED", "RUNNING", "CANCEL_REQUESTED"}
    ]
    if active_jobs:
        raise ProductionCleanupError("refusing cleanup while an active render job exists")
    return ProductionCleanupReport(
        episode_id=episode_id,
        clip_ids=clip_ids,
        candidate_ids=candidate_ids,
        render_job_ids=tuple(item.id for item in jobs),
        pipeline_run_ids=tuple(item.id for item in runs),
        planning_revision_ids=tuple(item.id for item in revisions),
        qc_job_ids=tuple(item.id for item in qc_jobs),
        executed=False,
    )


def clear_episode_production(session: Session, episode_id: uuid.UUID) -> ProductionCleanupReport:
    report = inspect_episode_production(session, episode_id)
    if report.qc_job_ids:
        session.execute(delete(QCJobEvent).where(QCJobEvent.job_id.in_(report.qc_job_ids)))
        session.execute(delete(QCJob).where(QCJob.id.in_(report.qc_job_ids)))
    if report.pipeline_run_ids:
        session.execute(
            delete(PipelineRunEvent).where(PipelineRunEvent.run_id.in_(report.pipeline_run_ids))
        )
        session.execute(delete(PipelineRun).where(PipelineRun.id.in_(report.pipeline_run_ids)))
    if report.planning_revision_ids:
        session.execute(
            delete(PlanningRevision).where(PlanningRevision.id.in_(report.planning_revision_ids))
        )
    if report.clip_ids:
        session.execute(delete(RenderJob).where(RenderJob.candidate_id.in_(report.candidate_ids)))
        session.execute(delete(Candidate).where(Candidate.id.in_(report.candidate_ids)))
        session.execute(delete(Clip).where(Clip.id.in_(report.clip_ids)))
    session.commit()
    return ProductionCleanupReport(
        episode_id=report.episode_id,
        clip_ids=report.clip_ids,
        candidate_ids=report.candidate_ids,
        render_job_ids=report.render_job_ids,
        pipeline_run_ids=report.pipeline_run_ids,
        planning_revision_ids=report.planning_revision_ids,
        qc_job_ids=report.qc_job_ids,
        executed=True,
    )
