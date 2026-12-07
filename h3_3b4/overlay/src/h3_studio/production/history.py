"""Explicit, backend-owned deletion of non-authoritative production history."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    NotificationActionAudit,
    NotificationDelivery,
    NotificationEvent,
    PipelineRun,
    PipelineRunEvent,
    ProductionCommand,
    QCJob,
    QCJobEvent,
    RenderJob,
    StoryEvent,
    StoryLedgerEntry,
    StoryProjection,
)
from h3_studio.domain.enums import CandidateStatus, ClipStatus, ProductionStatus, RenderJobStatus


class ProductionHistoryError(ValueError):
    """Raised when a deletion would cross an authority boundary."""


@dataclass(frozen=True, slots=True)
class CandidateDeletionReport:
    candidate_id: uuid.UUID
    deleted_files: tuple[str, ...]
    deleted: bool


@dataclass(frozen=True, slots=True)
class ProductionHistoryImpact:
    episode_id: uuid.UUID
    clip_ids: tuple[uuid.UUID, ...]
    candidate_ids: tuple[uuid.UUID, ...]
    render_job_ids: tuple[uuid.UUID, ...]
    has_canonical: bool
    active_jobs: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class ProductionHistoryDeletionReport:
    episode_id: uuid.UUID
    deleted_clip_ids: tuple[uuid.UUID, ...]
    deleted_candidate_ids: tuple[uuid.UUID, ...]
    deleted_files: tuple[str, ...]
    restored_canonical_clip_id: uuid.UUID | None


_DELETABLE = frozenset(
    {
        CandidateStatus.REJECTED,
        CandidateStatus.FAILED,
        CandidateStatus.ABORTED,
    }
)


def _owned_file(value: str | None, roots: tuple[Path, ...]) -> Path | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    for root in roots:
        resolved_root = root.expanduser().resolve()
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (resolved_root / candidate).resolve()
        )
        if resolved.is_relative_to(resolved_root) and resolved.is_file() and not resolved.is_symlink():
            return resolved
    return None


def delete_non_authoritative_candidate(
    session: Session,
    candidate_id: uuid.UUID,
    *,
    owned_file_roots: tuple[Path, ...] = (),
) -> CandidateDeletionReport:
    """Delete only a terminal, non-canonical Candidate and its owned artifacts.

    Unknown paths are deliberately left in place.  A DB row containing an
    arbitrary path is not sufficient authority to unlink a filesystem file.
    """

    candidate = session.get(Candidate, candidate_id)
    if candidate is None:
        raise ProductionHistoryError("candidate does not exist")
    if candidate.status not in _DELETABLE:
        raise ProductionHistoryError("only rejected, failed, or aborted Candidates can be deleted")
    if candidate.clip.canonical_candidate_id == candidate.id:
        raise ProductionHistoryError("canonical Candidate cannot be deleted")
    if candidate.canonical_video_path or candidate.canonical_latent_path:
        raise ProductionHistoryError("Candidate has canonical artifact authority")

    files: list[Path] = []
    for value in (candidate.video_path, candidate.latent_path):
        path = _owned_file(value, owned_file_roots)
        if path is not None and path not in files:
            files.append(path)
    for path in files:
        path.unlink()
    session.delete(candidate)
    session.commit()
    return CandidateDeletionReport(candidate_id, tuple(str(path) for path in files), True)


def production_history_impact(
    session: Session,
    episode_id: uuid.UUID,
    *,
    from_clip_index: int = 1,
) -> ProductionHistoryImpact:
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise ProductionHistoryError("episode does not exist")
    clips = list(
        session.scalars(
            select(Clip).where(
                Clip.episode_id == episode_id,
                Clip.clip_index >= from_clip_index,
            )
        )
    )
    clip_ids = tuple(item.id for item in clips)
    candidates = list(
        session.scalars(select(Candidate).where(Candidate.clip_id.in_(clip_ids)))
    ) if clip_ids else []
    candidate_ids = tuple(item.id for item in candidates)
    jobs = list(
        session.scalars(select(RenderJob).where(RenderJob.candidate_id.in_(candidate_ids)))
    ) if candidate_ids else []
    active = tuple(
        item.id
        for item in jobs
        if item.status in {
            RenderJobStatus.QUEUED,
            RenderJobStatus.SUBMITTED,
            RenderJobStatus.RUNNING,
            RenderJobStatus.CANCEL_REQUESTED,
        }
    )
    return ProductionHistoryImpact(
        episode_id,
        clip_ids,
        candidate_ids,
        tuple(item.id for item in jobs),
        any(item.canonical_candidate_id is not None for item in clips),
        active,
    )


def _remove_owned_artifacts(
    candidates: list[Candidate],
    roots: tuple[Path, ...],
) -> tuple[str, ...]:
    removed: list[str] = []
    for candidate in candidates:
        for value in (
            candidate.video_path,
            candidate.latent_path,
            candidate.canonical_video_path,
            candidate.canonical_latent_path,
        ):
            path = _owned_file(value, roots)
            if path is not None and str(path) not in removed:
                path.unlink()
                removed.append(str(path))
    return tuple(removed)


def delete_production_suffix(
    session: Session,
    episode_id: uuid.UUID,
    from_clip_index: int,
    *,
    confirmation: str,
    owned_file_roots: tuple[Path, ...] = (),
) -> ProductionHistoryDeletionReport:
    if from_clip_index < 1:
        raise ProductionHistoryError("clip index must be positive")
    if confirmation != f"DELETE CLIP {from_clip_index} ONWARD":
        raise ProductionHistoryError("explicit suffix deletion confirmation is required")
    impact = production_history_impact(session, episode_id, from_clip_index=from_clip_index)
    if impact.active_jobs:
        raise ProductionHistoryError("active RenderJobs must finish before deleting production history")
    episode = session.get(Episode, episode_id)
    assert episode is not None
    candidates = list(session.scalars(select(Candidate).where(Candidate.id.in_(impact.candidate_ids)))) if impact.candidate_ids else []
    prior = session.scalar(
        select(Clip)
        .where(Clip.episode_id == episode_id, Clip.clip_index < from_clip_index, Clip.status == ClipStatus.ACCEPTED)
        .order_by(Clip.clip_index.desc())
        .limit(1)
    )
    if prior is not None and prior.canonical_candidate_id is None:
        raise ProductionHistoryError("previous canonical Clip is incomplete")
    removed_files = _remove_owned_artifacts(candidates, owned_file_roots)
    if impact.candidate_ids:
        qc_ids = list(session.scalars(select(QCJob.id).where(QCJob.candidate_id.in_(impact.candidate_ids))))
        if qc_ids:
            session.execute(delete(QCJobEvent).where(QCJobEvent.job_id.in_(qc_ids)))
            session.execute(delete(QCJob).where(QCJob.id.in_(qc_ids)))
    session.execute(delete(StoryLedgerEntry).where(StoryLedgerEntry.clip_id.in_(impact.clip_ids)))
    run_filter = [PipelineRun.episode_id == episode_id]
    if impact.candidate_ids:
        run_filter.append(
            (PipelineRun.candidate_id.in_(impact.candidate_ids))
            | (PipelineRun.clip_id.in_(impact.clip_ids))
        )
    else:
        run_filter.append(PipelineRun.clip_id.in_(impact.clip_ids))
    run_ids = select(PipelineRun.id).where(*run_filter)
    session.execute(delete(PipelineRunEvent).where(PipelineRunEvent.run_id.in_(run_ids)))
    session.execute(delete(PipelineRun).where(*run_filter))
    if impact.candidate_ids:
        session.execute(delete(RenderJob).where(RenderJob.candidate_id.in_(impact.candidate_ids)))
        session.execute(delete(Candidate).where(Candidate.id.in_(impact.candidate_ids)))
    if impact.clip_ids:
        session.execute(delete(Clip).where(Clip.id.in_(impact.clip_ids)))
    episode.last_canonical_clip_id = prior.id if prior is not None else None
    episode.current_clip_id = prior.id if prior is not None else None
    episode.canonical_story_state_json = dict(prior.actual_ending_state_json or {}) if prior else {}
    episode.production_status = ProductionStatus.IDLE
    session.commit()
    return ProductionHistoryDeletionReport(
        episode_id,
        impact.clip_ids,
        impact.candidate_ids,
        removed_files,
        prior.id if prior else None,
    )


def reset_episode_production_history(
    session: Session,
    episode_id: uuid.UUID,
    *,
    confirmation: str,
    owned_file_roots: tuple[Path, ...] = (),
) -> ProductionHistoryDeletionReport:
    if confirmation != "RESET PRODUCTION HISTORY":
        raise ProductionHistoryError("explicit production reset confirmation is required")
    impact = production_history_impact(session, episode_id)
    if impact.active_jobs:
        raise ProductionHistoryError("active RenderJobs must finish before resetting production history")
    candidates = list(session.scalars(select(Candidate).where(Candidate.id.in_(impact.candidate_ids)))) if impact.candidate_ids else []
    removed_files = _remove_owned_artifacts(candidates, owned_file_roots)
    if impact.candidate_ids:
        qc_ids = list(session.scalars(select(QCJob.id).where(QCJob.candidate_id.in_(impact.candidate_ids))))
        if qc_ids:
            session.execute(delete(QCJobEvent).where(QCJobEvent.job_id.in_(qc_ids)))
            session.execute(delete(QCJob).where(QCJob.id.in_(qc_ids)))
    session.execute(delete(StoryLedgerEntry).where(StoryLedgerEntry.episode_id == episode_id))
    session.execute(delete(ProductionCommand).where(ProductionCommand.episode_id == episode_id))
    notification_ids = select(NotificationEvent.id).where(
        (NotificationEvent.episode_id == episode_id)
        | (func.json_extract(NotificationEvent.target_json, "$.episode_id") == str(episode_id))
    )
    session.execute(delete(NotificationActionAudit).where(NotificationActionAudit.notification_id.in_(notification_ids)))
    session.execute(delete(NotificationDelivery).where(NotificationDelivery.notification_id.in_(notification_ids)))
    session.execute(delete(NotificationEvent).where(NotificationEvent.id.in_(notification_ids)))
    # Older builds did not persist episode scope in notification rows. For an
    # explicit reset, orphaned candidate lifecycle events are safe to remove
    # only when their referenced production entities no longer exist; authored
    # connectivity/configuration events are retained.
    orphan_lifecycle_ids = select(NotificationEvent.id).where(
        NotificationEvent.event_type.in_(
            ("REVIEW_PENDING", "CANDIDATE_APPROVED", "CANDIDATE_REJECTED", "AUTO_NEXT_STARTED", "AUTO_REGENERATION_STARTED")
        ),
        NotificationEvent.candidate_id.is_(None),
        func.json_extract(NotificationEvent.target_json, "$.candidate_id").is_not(None),
        ~func.replace(
            func.json_extract(NotificationEvent.target_json, "$.candidate_id"), "-", ""
        ).in_(select(Candidate.id)),
    )
    session.execute(delete(NotificationActionAudit).where(NotificationActionAudit.notification_id.in_(orphan_lifecycle_ids)))
    session.execute(delete(NotificationDelivery).where(NotificationDelivery.notification_id.in_(orphan_lifecycle_ids)))
    session.execute(delete(NotificationEvent).where(NotificationEvent.id.in_(orphan_lifecycle_ids)))
    # Production story events are derived from generated Candidates. Remove
    # them and rebuild the remaining authored event chain so the projection
    # remains hash-valid after reset.
    production_event_types = {
        "CANDIDATE_RENDERED",
        "CANDIDATE_REJECTED",
        "CANDIDATE_APPROVED",
        "CANONICAL_STATE_UPDATED",
        "PACING_EVALUATED",
    }
    session.execute(
        delete(StoryEvent).where(
            StoryEvent.episode_id == episode_id,
            StoryEvent.event_type.in_(production_event_types),
        )
    )
    _rebuild_story_event_chain(session, episode_id)
    run_ids = select(PipelineRun.id).where(PipelineRun.episode_id == episode_id)
    session.execute(delete(PipelineRunEvent).where(PipelineRunEvent.run_id.in_(run_ids)))
    session.execute(delete(PipelineRun).where(PipelineRun.episode_id == episode_id))
    if impact.candidate_ids:
        session.execute(delete(RenderJob).where(RenderJob.candidate_id.in_(impact.candidate_ids)))
        session.execute(delete(Candidate).where(Candidate.id.in_(impact.candidate_ids)))
    if impact.clip_ids:
        session.execute(delete(Clip).where(Clip.id.in_(impact.clip_ids)))
    episode = session.get(Episode, episode_id)
    assert episode is not None
    episode.current_clip_id = None
    episode.last_canonical_clip_id = None
    episode.canonical_story_state_json = {}
    episode.production_status = ProductionStatus.IDLE
    projection = session.scalar(select(StoryProjection).where(StoryProjection.episode_id == episode_id))
    if projection is not None:
        from h3_studio.story.events import projection_hash, replay_story_projection

        snapshot = replay_story_projection(session, episode_id)
        projection.last_event_sequence = snapshot.last_event_sequence
        projection.bible_json = snapshot.bible.model_dump(mode="json") if snapshot.bible else {}
        projection.memory_json = snapshot.memory.model_dump(mode="json")
        projection.clock_json = snapshot.clock.model_dump(mode="json")
        projection.pacing_json = snapshot.pacing.model_dump(mode="json") if snapshot.pacing else {}
        projection.projection_hash = projection_hash(projection)
    session.commit()
    return ProductionHistoryDeletionReport(
        episode_id,
        impact.clip_ids,
        impact.candidate_ids,
        removed_files,
        None,
    )


def _rebuild_story_event_chain(session: Session, episode_id: uuid.UUID) -> None:
    """Re-number and re-hash retained authored events after a production reset."""
    events = list(
        session.scalars(
            select(StoryEvent)
            .where(StoryEvent.episode_id == episode_id)
            .order_by(StoryEvent.created_at, StoryEvent.id)
        )
    )
    previous_hash: str | None = None
    for sequence, event in enumerate(events, start=1):
        event.sequence_number = sequence
        event.previous_hash = previous_hash
        canonical = {
            "episode_id": str(episode_id),
            "sequence_number": sequence,
            "event_type": event.event_type.value,
            "aggregate_type": event.aggregate_type,
            "aggregate_id": event.aggregate_id,
            "actor_type": event.actor_type.value,
            "actor_id": event.actor_id,
            "payload": event.payload_json,
            "correlation_id": event.correlation_id,
            "idempotency_key": event.idempotency_key,
            "schema_version": event.schema_version,
            "previous_hash": previous_hash,
        }
        event.event_hash = hashlib.sha256(
            json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        previous_hash = event.event_hash
