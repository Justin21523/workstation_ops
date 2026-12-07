"""LF2-R4T-F13: single-flight production-work ownership per Episode.

Live-run finding: a manual retry (``auto_prepare_next_candidate``) and an
automatic Phase B regeneration (``review_command_service.execute_review_command``)
could both reach ``runtime_service.switch()`` for the same Episode
concurrently. ``RuntimeResourceManager.transition_to`` already serializes
that correctly with its own ``asyncio.Lock`` (fail-fast
``RESOURCE_TRANSITION_IN_PROGRESS``), but nothing upstream ever prevented
the second caller from starting a second LLM/render request in the first
place.

This backend tracks in-flight production work via **two separate tables**
(discovered during F13 research, not assumed): ``ProductionCommand`` for
review-triggered Phase B, and ``PipelineRun`` for ``auto-prepare-next``.
Rather than unify them (out of scope for a stability closure pass), the
lease token on ``Episode`` is table-agnostic: ``active_production_command_id``
plus ``active_production_command_kind`` ("COMMAND" or "PIPELINE_RUN") says
which table to resolve. The claim itself is a single conditional
``UPDATE ... WHERE active_production_command_id IS NULL`` -- atomic,
crash-recoverable, and needs no new locking primitive.

A losing caller never calls the LLM -- it observes the existing lease's
id/stage/heartbeat instead. A stale lease (the owning row's heartbeat/
last-update exceeded ``stale_after_sec``, meaning the owning process likely
crashed) is reclaimable, mirroring ``qc_jobs.recover_orphaned_qc_jobs``'s
heartbeat-based recovery.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from h3_studio.db.models import Episode, PipelineRun, ProductionCommand

DEFAULT_STALE_AFTER_SEC = 180

LeaseKind = Literal["COMMAND", "PIPELINE_RUN"]

_TERMINAL_COMMAND_STATUSES = {"COMPLETE", "FAILED"}
_TERMINAL_PIPELINE_RUN_STATUSES = {
    "COMPLETE",
    "FAILED",
    "COMPLETED",
    "SUCCEEDED",
    "PASSED",
    "STOPPED",
    "BLOCKED",
}


@dataclass(frozen=True, slots=True)
class ActiveLease:
    command_id: UUID
    kind: LeaseKind
    current_stage: str | None
    heartbeat_at: datetime | None
    status: str


def try_claim_episode_production_lease(
    session: Session, *, episode_id: UUID, command_id: UUID, kind: LeaseKind
) -> bool:
    """Atomically claim episode-level exclusivity for ``command_id``.

    Returns True if this caller now owns the lease, False if another unit
    of work already holds it (the caller must not proceed to acquire the
    LLM/render runtime in that case).
    """
    result = cast(
        CursorResult[Any],
        session.execute(
            update(Episode)
            .where(Episode.id == episode_id, Episode.active_production_command_id.is_(None))
            .values(active_production_command_id=command_id, active_production_command_kind=kind)
        ),
    )
    session.flush()
    # A Core UPDATE does not reliably sync back into an already-loaded ORM
    # Episode instance's identity-mapped attributes within this same
    # session -- expire so the next session.get(Episode, ...) re-reads the
    # row this call just wrote, rather than a stale cached value.
    session.expire_all()
    return bool(result.rowcount == 1)


def release_episode_production_lease(
    session: Session, *, episode_id: UUID, command_id: UUID
) -> None:
    """Release the lease, but only if it is still held by this exact
    command -- never clear a different (newer) command's active claim."""
    session.execute(
        update(Episode)
        .where(
            Episode.id == episode_id,
            Episode.active_production_command_id == command_id,
        )
        .values(active_production_command_id=None, active_production_command_kind=None)
    )
    session.flush()
    session.expire_all()


def get_active_lease(
    session: Session, *, episode_id: UUID, stale_after_sec: int = DEFAULT_STALE_AFTER_SEC
) -> ActiveLease | None:
    """Return the currently active lease, if any and not stale.

    A stale lease is treated as abandoned and automatically released here
    so the next caller can claim fresh.
    """
    episode = session.get(Episode, episode_id)
    if episode is None or episode.active_production_command_id is None:
        return None
    token = episode.active_production_command_id
    kind = episode.active_production_command_kind
    # NOTE: this codebase mixes naive-local and naive-UTC timestamps.
    # Application-set heartbeat fields (review_command_service.py's
    # `heartbeat_at = datetime.now()`) are naive LOCAL time; TimestampMixin's
    # `created_at`/`updated_at` (server_default=func.now(), SQLite's
    # CURRENT_TIMESTAMP) are naive UTC. Comparing either against the wrong
    # "now" silently disables staleness detection (a UTC value looks hours
    # in the past against local-now; a local value looks hours in the
    # future against utc-now) -- normalize per-field-origin instead of
    # picking one "now" for both.
    now_local = datetime.now()
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    local_cutoff = now_local - timedelta(seconds=stale_after_sec)
    utc_cutoff = now_utc - timedelta(seconds=stale_after_sec)

    if kind == "PIPELINE_RUN":
        run = session.get(PipelineRun, token)
        if run is None or run.status in _TERMINAL_PIPELINE_RUN_STATUSES:
            release_episode_production_lease(session, episode_id=episode_id, command_id=token)
            return None
        # updated_at is TimestampMixin's server-default -- UTC.
        if run.updated_at is not None and run.updated_at <= utc_cutoff:
            release_episode_production_lease(session, episode_id=episode_id, command_id=token)
            return None
        return ActiveLease(
            command_id=run.id,
            kind="PIPELINE_RUN",
            current_stage=run.stage,
            heartbeat_at=run.updated_at,
            status=run.status,
        )

    # Default/legacy: ProductionCommand.
    command = session.get(ProductionCommand, token)
    if command is None or command.status in _TERMINAL_COMMAND_STATUSES:
        release_episode_production_lease(session, episode_id=episode_id, command_id=token)
        return None
    # heartbeat_at is application-set local time when present; created_at is
    # the UTC server-default fallback when it was never set.
    is_stale = (
        command.heartbeat_at is not None and command.heartbeat_at <= local_cutoff
    ) or (
        command.heartbeat_at is None
        and command.created_at is not None
        and command.created_at <= utc_cutoff
    )
    if is_stale:
        release_episode_production_lease(session, episode_id=episode_id, command_id=command.id)
        return None
    return ActiveLease(
        command_id=command.id,
        kind="COMMAND",
        current_stage=command.current_stage,
        heartbeat_at=command.heartbeat_at,
        status=command.status,
    )


def already_in_progress_response(lease: ActiveLease) -> dict[str, Any]:
    """Standard response body for a caller that lost the single-flight race."""
    return {
        "status": "ALREADY_IN_PROGRESS",
        "command_id": str(lease.command_id),
        "kind": lease.kind,
        "current_stage": lease.current_stage,
        "heartbeat_at": lease.heartbeat_at.isoformat() if lease.heartbeat_at else None,
        "message": "Production already in progress.",
    }
