"""Pipeline run liveness authority, supersession, and retirement domain rules.

Pre-Phase-B Remediation H:
Authoritative PipelineRun Liveness & Retirement.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    PipelineRun,
    PipelineRunEvent,
    ProductionCommand,
)
from h3_studio.production.command_authority import resolve_command_target_clip_index
from h3_studio.production.production_lease import get_active_lease

DEFAULT_PIPELINE_LEASE_TIMEOUT_SEC = 300


class PipelineRunLiveness(str, Enum):
    """Authoritative liveness classification for a PipelineRun."""

    LIVE_CURRENT_RUN = "LIVE_CURRENT_RUN"
    STALE_ABANDONED_RUN = "STALE_ABANDONED_RUN"
    SUPERSEDED_RUN = "SUPERSEDED_RUN"
    TERMINAL_RUN = "TERMINAL_RUN"


def is_timestamp_fresh(ts: datetime | None, timeout_sec: int) -> bool:
    """Check if a timestamp is within timeout_sec from now, handling naive UTC/local."""
    if ts is None:
        return False
    if ts.tzinfo is not None:
        now_utc = datetime.now(UTC)
        return (now_utc - ts).total_seconds() < timeout_sec

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    now_local = datetime.now()
    diff_utc = (now_utc - ts).total_seconds()
    diff_local = (now_local - ts).total_seconds()
    fresh_utc = -60 <= diff_utc < timeout_sec
    fresh_local = -60 <= diff_local < timeout_sec
    return fresh_utc or fresh_local


def resolve_pipeline_run_target_clip_index(run: PipelineRun, session: Session) -> int | None:
    """Resolve the intended target clip_index for a PipelineRun.

    Checks:
    1. Direct clip association
    2. Candidate association and lineage
    3. Planning evidence JSON packet / target snapshots
    4. Structured idempotency keys (advance-after-approval, regenerate-after-rejection, clip regex)
    5. Associated ProductionCommand target resolution
    6. PipelineRunEvents payload
    """
    # 1. Direct clip association
    if run.clip_id is not None:
        clip = session.get(Clip, run.clip_id)
        if clip is not None:
            return clip.clip_index

    # 2. Candidate association
    if run.candidate_id is not None:
        cand = session.get(Candidate, run.candidate_id)
        if cand is not None and cand.clip is not None:
            return cand.clip.clip_index

    # 3. Planning evidence JSON
    evidence = dict(run.planning_evidence_json or {})
    for key in ("clip_index", "target_clip_index", "target_clip_number", "save_clip_index"):
        val = evidence.get(key)
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    pkt = evidence.get("planning", {}).get("packet", {})
    if isinstance(pkt, dict):
        val = pkt.get("clip_index")
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    target_dict = evidence.get("target")
    if isinstance(target_dict, dict):
        val = target_dict.get("clip_index")
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    # 4. Idempotency key inspection
    idem = str(run.idempotency_key or "")
    if idem:
        # Check matching ProductionCommand
        cmd = session.scalar(
            select(ProductionCommand).where(ProductionCommand.idempotency_key == idem)
        )
        if cmd is not None:
            cmd_target = resolve_command_target_clip_index(cmd, session)
            if cmd_target is not None:
                return cmd_target

        # Check matching Candidate
        cand = session.scalar(
            select(Candidate).where(Candidate.production_command_key == idem)
        )
        if cand is not None and cand.clip is not None:
            return cand.clip.clip_index

        # advance-after-approval:<candidate_id>
        if idem.startswith("advance-after-approval:"):
            cand_id_str = idem.split(":", 1)[1]
            try:
                src_cand = session.get(Candidate, uuid.UUID(cand_id_str))
                if src_cand is not None and src_cand.clip is not None:
                    return src_cand.clip.clip_index + 1
            except (ValueError, TypeError):
                pass

        # regenerate-after-rejection:<candidate_id>
        if idem.startswith("regenerate-after-rejection:"):
            cand_id_str = idem.split(":", 1)[1]
            try:
                src_cand = session.get(Candidate, uuid.UUID(cand_id_str))
                if src_cand is not None and src_cand.clip is not None:
                    return src_cand.clip.clip_index
            except (ValueError, TypeError):
                pass

        # Regex clip pattern, e.g. "clip13", "clip-13", "clip_13"
        m = re.search(r"clip[-_]?(\d+)", idem, re.IGNORECASE)
        if m:
            try:
                return int(m.group(1))
            except (ValueError, TypeError):
                pass

    # 5. Pipeline run events payload
    events = session.scalars(
        select(PipelineRunEvent)
        .where(PipelineRunEvent.run_id == run.id)
        .order_by(PipelineRunEvent.sequence)
    ).all()
    for ev in events:
        payload = dict(ev.payload_json or {})
        for key in ("clip_index", "target_clip_index", "target_clip_number"):
            val = payload.get(key)
            if val is not None:
                try:
                    return int(val)
                except (ValueError, TypeError):
                    pass
        if payload.get("candidate_id"):
            try:
                ev_cand = session.get(Candidate, uuid.UUID(str(payload["candidate_id"])))
                if ev_cand is not None and ev_cand.clip is not None:
                    return ev_cand.clip.clip_index
            except (ValueError, TypeError):
                pass

    return None


def classify_pipeline_run(
    run: PipelineRun,
    session: Session,
    *,
    target_clip_index: int | None = None,
    lease_timeout_sec: int = DEFAULT_PIPELINE_LEASE_TIMEOUT_SEC,
) -> PipelineRunLiveness:
    """Classify the authoritative liveness state of a PipelineRun.

    Distinguishes:
    - TERMINAL_RUN: run has completed, failed, or reached a terminal state.
    - SUPERSEDED_RUN: run targeted a canonicalized slot, or newer runs/commands have resolved it.
    - STALE_ABANDONED_RUN: run is RUNNING but heartbeat/lease expired with no active owner.
    - LIVE_CURRENT_RUN: genuinely active work owning current production.
    """
    if run.status != "RUNNING":
        return PipelineRunLiveness.TERMINAL_RUN

    episode = session.get(Episode, run.episode_id)
    if episode is None:
        return PipelineRunLiveness.SUPERSEDED_RUN

    # Canonical advancement check
    canonical_clip_index = 0
    if episode.last_canonical_clip_id is not None:
        last_clip = session.get(Clip, episode.last_canonical_clip_id)
        if last_clip is not None:
            canonical_clip_index = last_clip.clip_index

    run_target = resolve_pipeline_run_target_clip_index(run, session)
    if run_target is not None:
        if run_target <= canonical_clip_index:
            return PipelineRunLiveness.SUPERSEDED_RUN
        if target_clip_index is not None and run_target != target_clip_index:
            return PipelineRunLiveness.SUPERSEDED_RUN

    # Supersession by newer PipelineRuns
    # If another PipelineRun for this episode was created after this run,
    # and this run is not actively holding the exclusive production lease, it is superseded.
    newer_run = session.scalar(
        select(PipelineRun.id)
        .where(
            PipelineRun.episode_id == run.episode_id,
            PipelineRun.id != run.id,
            PipelineRun.created_at > run.created_at,
        )
        .limit(1)
    )
    lease = get_active_lease(session, episode_id=episode.id, stale_after_sec=lease_timeout_sec)
    if newer_run is not None and (lease is None or lease.command_id != run.id):
        return PipelineRunLiveness.SUPERSEDED_RUN

    # Heartbeat and lease freshness
    timestamp = run.updated_at or run.started_at or run.created_at
    fresh = is_timestamp_fresh(timestamp, lease_timeout_sec)

    has_valid_lease = lease is not None and lease.command_id == run.id

    if has_valid_lease:
        return PipelineRunLiveness.LIVE_CURRENT_RUN

    if not fresh:
        return PipelineRunLiveness.STALE_ABANDONED_RUN

    # Fresh timestamp without lease:
    # If another command actively owns the episode, this run is not authoritative.
    if episode.active_production_command_id is not None and episode.active_production_command_id != run.id:
        return PipelineRunLiveness.SUPERSEDED_RUN

    return PipelineRunLiveness.LIVE_CURRENT_RUN


def is_pipeline_run_authoritatively_active(
    run: PipelineRun,
    session: Session,
    *,
    target_clip_index: int | None = None,
    lease_timeout_sec: int = DEFAULT_PIPELINE_LEASE_TIMEOUT_SEC,
) -> bool:
    """Return True iff the pipeline run is genuinely active and owns current production."""
    liveness = classify_pipeline_run(
        run,
        session,
        target_clip_index=target_clip_index,
        lease_timeout_sec=lease_timeout_sec,
    )
    return liveness == PipelineRunLiveness.LIVE_CURRENT_RUN


def retire_pipeline_run(
    session: Session,
    run: PipelineRun,
    *,
    reason: str,
    error_message: str | None = None,
) -> None:
    """Safely transition an abandoned or superseded PipelineRun to terminal FAILED state."""
    if run.status != "RUNNING":
        return

    previous_stage = run.stage
    run.status = "FAILED"
    run.error_code = reason
    run.error_message = error_message or f"Pipeline run retired during recovery: {reason}"
    now_ts = datetime.now()
    run.completed_at = now_ts

    sequence = (
        session.scalar(
            select(func.max(PipelineRunEvent.sequence)).where(
                PipelineRunEvent.run_id == run.id
            )
        )
        or 0
    ) + 1

    session.add(
        PipelineRunEvent(
            run_id=run.id,
            sequence=sequence,
            event_type="RECOVERY_RETIRED",
            previous_status=previous_stage,
            next_status="FAILED",
            payload_json={
                "reason": reason,
                "previous_stage": previous_stage,
                "retired_at": now_ts.isoformat(),
            },
            actor_type="SYSTEM",
        )
    )

    episode = session.get(Episode, run.episode_id)
    if episode is not None and episode.active_production_command_id == run.id:
        episode.active_production_command_id = None
        episode.active_production_command_kind = None


def recover_stale_pipeline_runs(
    session: Session,
    *,
    episode_id: uuid.UUID | None = None,
    target_clip_index: int | None = None,
    lease_timeout_sec: int = DEFAULT_PIPELINE_LEASE_TIMEOUT_SEC,
) -> list[PipelineRun]:
    """Recover and retire abandoned or superseded RUNNING pipeline runs."""
    stmt = select(PipelineRun).where(PipelineRun.status == "RUNNING")
    if episode_id is not None:
        stmt = stmt.where(PipelineRun.episode_id == episode_id)
    try:
        runs = list(session.scalars(stmt))
    except OperationalError:
        session.rollback()
        return []

    retired: list[PipelineRun] = []
    for run in runs:
        liveness = classify_pipeline_run(
            run,
            session,
            target_clip_index=target_clip_index,
            lease_timeout_sec=lease_timeout_sec,
        )
        if liveness == PipelineRunLiveness.SUPERSEDED_RUN:
            reason = "SUPERSEDED_PIPELINE_RUN"
            run_target = resolve_pipeline_run_target_clip_index(run, session)
            episode = session.get(Episode, run.episode_id)
            if episode and episode.last_canonical_clip_id:
                last_clip = session.get(Clip, episode.last_canonical_clip_id)
                if last_clip and run_target is not None and run_target <= last_clip.clip_index:
                    reason = "SUPERSEDED_BY_CANONICAL_PROMOTION"
            retire_pipeline_run(
                session,
                run,
                reason=reason,
                error_message=f"Pipeline run superseded by subsequent production ({reason}).",
            )
            retired.append(run)
        elif liveness == PipelineRunLiveness.STALE_ABANDONED_RUN:
            retire_pipeline_run(
                session,
                run,
                reason="ABANDONED_PIPELINE_RUN",
                error_message="Pipeline run abandoned: lease/heartbeat expired with no active owner.",
            )
            retired.append(run)

    if retired:
        session.commit()
    return retired


def retire_superseded_pipeline_runs_on_approval(
    session: Session,
    episode: Episode,
    approved_clip: Clip,
    approved_candidate: Candidate,
) -> list[PipelineRun]:
    """Retire outstanding PipelineRuns for slots up to approved_clip.clip_index."""
    stmt = (
        select(PipelineRun)
        .where(
            PipelineRun.episode_id == episode.id,
            PipelineRun.status == "RUNNING",
        )
    )
    try:
        runs = list(session.scalars(stmt))
    except OperationalError:
        session.rollback()
        return []
    retired: list[PipelineRun] = []
    for run in runs:
        target_idx = resolve_pipeline_run_target_clip_index(run, session)
        if target_idx is not None and target_idx <= approved_clip.clip_index:
            retire_pipeline_run(
                session,
                run,
                reason="SUPERSEDED_BY_CANONICAL_PROMOTION",
                error_message=(
                    f"Pipeline run targeting Clip {target_idx} superseded by "
                    f"canonical approval of Clip {approved_clip.clip_index} "
                    f"(Candidate {approved_candidate.id})."
                ),
            )
            retired.append(run)
    return retired
