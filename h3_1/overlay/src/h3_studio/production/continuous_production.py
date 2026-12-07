"""Backend-owned orchestration for the approve/reject production loop.

The review UI only records the human decision.  This module is the durable
handoff from that decision to the existing planning and render services.  It
does not alter canonical authority and it never approves a generated result.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import resolve_runtime_first_enabled
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    PipelineRun,
    PipelineRunEvent,
    ProductionCommand,
)
from h3_studio.domain.enums import RetryAction
from h3_studio.notifications import update_candidate_review_lifecycle
from h3_studio.production.checkpoint_compatibility import (
    build_checkpoint_compatibility_stamp,
    evaluate_resume_compatibility,
)
from h3_studio.production.feasibility_preflight import (
    SAFE_TO_PLAN,
    TIGHT_BUT_ALLOWED_TO_PLAN,
    build_auto_preflight_evidence,
)
from h3_studio.production.next_target import resolve_next_production_target
from h3_studio.production.pipeline_authority import (
    is_pipeline_run_authoritatively_active,
    recover_stale_pipeline_runs,
)
from h3_studio.production.pre_h3_gate import evaluate_pre_h3_readiness
from h3_studio.production.rejection_contract import rejection_indicates_unwanted_speech
from h3_studio.production.stages import (
    ProductionStage,
    mark_recoverable,
    touch_command,
    utcnow,
)


@dataclass(frozen=True, slots=True)
class ContinuousProductionResult:
    run_id: uuid.UUID | None
    candidate_id: uuid.UUID | None
    render_submitted: bool
    status: str = "SUBMITTED"


async def run_production_command_loop(
    request: Any,
    stop_event: Any,
    *,
    interval_sec: float = 2.0,
    lease_timeout_sec: int = 300,
) -> None:
    """Recover pending Phase-B commands after an API/process restart.

    F9 Section 8: stale-command detection previously ran only once, at app
    startup (``main.py``'s one-shot ``recover_production_commands`` call).
    A command that goes stale (worker crash, hung ComfyUI call, etc.) while
    the app keeps running was never reclassified until the next full
    restart. This loop now re-runs the same sweep every poll interval, so a
    RUNNING/FAILED_RETRYABLE/PHASE_B_FAILED command whose heartbeat exceeds
    ``lease_timeout_sec`` becomes RECOVERABLE promptly — no silent
    abandonment for the lifetime of one process.
    """
    factory: sessionmaker[Session] = request.app.state.session_factory
    while not stop_event.is_set():
        with factory() as sweep_session:
            recover_production_commands(sweep_session, lease_timeout_sec=lease_timeout_sec)
        command_id: uuid.UUID | None = None
        command_key: str | None = None
        episode_id: uuid.UUID | None = None
        trigger = "AUTO_APPROVE"
        retry_action: RetryAction | None = None
        parent_candidate_id: uuid.UUID | None = None
        with factory() as session:
            try:
                commands = list(
                    session.scalars(
                        select(ProductionCommand)
                        .join(Episode, Episode.id == ProductionCommand.episode_id)
                        .where(
                            ProductionCommand.status.in_(("PENDING", "RECOVERABLE")),
                            ProductionCommand.created_at
                            <= datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=2),
                        )
                        .order_by(ProductionCommand.created_at)
                    )
                )
            except OperationalError:
                # Test/legacy databases may predate the durable command table;
                # the API remains usable and the loop retries after migration.
                session.rollback()
                commands = []
            command = None
            for candidate in commands:
                episode = session.get(Episode, candidate.episode_id)
                if episode is not None and normalize_automation_mode(
                    (episode.settings_json or {}).get("automation_mode", "AUTO")
                ) == "AUTO":
                    compat = evaluate_resume_compatibility(
                        checkpoint_json=candidate.checkpoint_json,
                        current_last_canonical_clip_id=(
                            str(episode.last_canonical_clip_id)
                            if episode.last_canonical_clip_id
                            else None
                        ),
                    )
                    if not compat.may_resume:
                        # Leave historical RECOVERABLE commands visible for
                        # operator recovery, but never claim them in AUTO.
                        continue
                    preflight = build_auto_preflight_evidence(
                        session, episode, settings=getattr(request.app.state, "settings", None)
                    )
                    if preflight["operator_status"] not in {
                        SAFE_TO_PLAN, TIGHT_BUT_ALLOWED_TO_PLAN
                    }:
                        continue
                    command = candidate
                    break
            if command is not None:
                command.status = "RUNNING"
                command.current_stage = ProductionStage.COMMAND_CLAIMED.value
                command.claimed_at = utcnow()
                command.heartbeat_at = utcnow()
                session.commit()
                command_id = command.id
                command_key = command.idempotency_key
                episode_id = command.episode_id
                trigger = (
                    "AUTO_REJECT"
                    if command.command_type == "REGENERATE_AFTER_REJECTION"
                    else "AUTO_APPROVE"
                )
                raw_retry = (command.target_snapshot_json or {}).get("retry_action")
                if raw_retry:
                    try:
                        retry_action = RetryAction(str(raw_retry))
                    except ValueError:
                        retry_action = None
                raw_parent = (command.target_snapshot_json or {}).get("source_candidate_id")
                if raw_parent:
                    parent_candidate_id = uuid.UUID(str(raw_parent))
        if command_id is not None and command_key is not None and episode_id is not None:
            try:
                await auto_produce_next(
                    request,
                    episode_id,
                    idempotency_key=command_key,
                    trigger=trigger,
                    parent_candidate_id=parent_candidate_id,
                    retry_action=retry_action,
                )
            except Exception as exc:
                with factory() as session:
                    command = session.get(ProductionCommand, command_id)
                    if command is not None and command.status == "RUNNING":
                        mark_recoverable(
                            session,
                            command,
                            error_code="PHASE_B_FAILED",
                            diagnostic=str(exc),
                            checkpoint={"exception_type": type(exc).__name__},
                        )
                        command.failure_evidence_json = {"error": str(exc)[:1000]}
                        session.commit()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_sec)
        except TimeoutError:
            continue


def recover_production_commands(session: Session, *, lease_timeout_sec: int = 300) -> int:
    """Return abandoned Phase-B commands to a retryable durable state."""
    cutoff = utcnow() - timedelta(seconds=lease_timeout_sec)
    try:
        commands = list(
            session.scalars(
                select(ProductionCommand).where(
                    ProductionCommand.status.in_(
                        ("RUNNING", "STARTED", "PENDING", "PHASE_A_COMMITTED", "FAILED_RETRYABLE", "PHASE_B_FAILED")
                    ),
                    (
                        ProductionCommand.heartbeat_at.is_not(None)
                        & (ProductionCommand.heartbeat_at < cutoff)
                    )
                    | (
                        ProductionCommand.heartbeat_at.is_(None)
                        & ProductionCommand.claimed_at.is_not(None)
                        & (ProductionCommand.claimed_at < cutoff)
                    )
                    | (
                        ProductionCommand.heartbeat_at.is_(None)
                        & ProductionCommand.claimed_at.is_(None)
                        & (ProductionCommand.created_at < cutoff)
                    ),
                )
            )
        )
    except OperationalError:
        session.rollback()
        return 0
    for command in commands:
        command.status = "RECOVERABLE"
        command.claimed_at = None
        command.current_stage = ProductionStage.RECOVERABLE.value
        command.retryable = True
        command.retry_strategy = "RESUME_CHECKPOINT"
        touch_command(
            session,
            command,
            stage="RECOVERABLE",
            status="RECOVERABLE",
            error_code="PRODUCTION_COMMAND_STALE",
            safe_diagnostic="Production command heartbeat exceeded the recovery lease timeout.",
        )
        if command.episode_id:
            episode = session.get(Episode, command.episode_id)
            if episode is not None and episode.active_production_command_id == command.id:
                episode.active_production_command_id = None
                episode.active_production_command_kind = None
    if commands:
        session.commit()
    return len(commands)


def normalize_automation_mode(value: object) -> str:
    """Map legacy assisted names to the current review-gated AUTO mode."""
    mode = str(value or "AUTO").upper()
    return "AUTO" if mode in {"ASSISTED", "SEMI_AUTOMATIC"} else mode


async def resume_production_command(
    request: Any,
    command_id: uuid.UUID,
) -> ContinuousProductionResult:
    """Resume one durable command from its persisted checkpoint.

    The command scope is authoritative.  The caller's selected project or
    episode is never used to retarget an existing command, and an existing
    Candidate/ComfyUI prompt is reused by ``auto_produce_next``.
    """

    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        command = session.get(ProductionCommand, command_id)
        if command is None:
            raise ValueError("production command does not exist")
        if command.status in {"COMPLETE", "REVIEW_PENDING"}:
            run = session.get(PipelineRun, command.pipeline_run_id) if command.pipeline_run_id else None
            return ContinuousProductionResult(
                run.id if run else None,
                command.candidate_id,
                command.candidate_id is not None,
                command.status,
            )
        if not command.retryable and command.status not in {"RUNNING", "RECOVERABLE"}:
            raise ValueError("production command is not resumable")
        scope = dict(command.scope_snapshot_json or {})
        episode_id = scope.get("episode_id") or command.episode_id
        if str(episode_id) != str(command.episode_id):
            raise ValueError("SCOPE_AUTHORITY_MISMATCH: command episode scope is corrupt")
        if scope.get("project_id") and str(scope["project_id"]) != str(command.project_id):
            raise ValueError("SCOPE_AUTHORITY_MISMATCH: command project scope is corrupt")
        # LF2-R4T-F15-A: fail-closed checkpoint compatibility, BEFORE any
        # persisted pointer (parent_candidate_id, retry_action) is trusted.
        # This is deliberately narrower than "does everything about the
        # world match" -- it only blocks on the one real replay-safety risk
        # this resume path actually has: a stale canonical-predecessor
        # pointer being silently reused (see
        # production/checkpoint_compatibility.py module docstring).
        episode_for_compat = session.get(Episode, command.episode_id)
        current_last_canonical_clip_id = (
            str(episode_for_compat.last_canonical_clip_id)
            if episode_for_compat is not None and episode_for_compat.last_canonical_clip_id
            else None
        )
        compat_result = evaluate_resume_compatibility(
            checkpoint_json=command.checkpoint_json,
            current_last_canonical_clip_id=current_last_canonical_clip_id,
        )
        if not compat_result.may_resume:
            raise ValueError(
                f"CHECKPOINT_RESUME_BLOCKED: {compat_result.status} -- "
                + "; ".join(compat_result.reasons)
            )
        key = command.idempotency_key
        retry_action_value = (command.target_snapshot_json or {}).get("retry_action")
        retry_action: RetryAction | None = None
        if retry_action_value:
            try:
                retry_action = RetryAction(str(retry_action_value))
            except ValueError:
                raise ValueError("invalid persisted retry action") from None
        parent_candidate_id: uuid.UUID | None = None
        source_candidate_id = (command.target_snapshot_json or {}).get(
            "source_candidate_id"
        )
        if command.command_type == "REGENERATE_AFTER_REJECTION" and source_candidate_id:
            try:
                parent_candidate_id = uuid.UUID(str(source_candidate_id))
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid persisted source candidate scope") from exc
        resume_direction = ""
        if command.command_type == "REGENERATE_AFTER_REJECTION" and parent_candidate_id:
            source_candidate = session.get(Candidate, parent_candidate_id)
            source_spec = (
                dict(source_candidate.clip_spec_json or {})
                if source_candidate is not None
                else {}
            )
            persisted_rejection_reason = (command.target_snapshot_json or {}).get(
                "rejection_reason"
            )
            if not source_spec.get("dialogue_turns") and rejection_indicates_unwanted_speech(
                persisted_rejection_reason
            ):
                resume_direction = (
                    "Preserve this rejected Clip as SILENT. Do not include dialogue, vocal "
                    "events, breath, exhale, sigh, hum, or any intentional character sound; "
                    "keep every mouth closed. Use environmental ambience and foley only."
                )
    return await auto_produce_next(
        request,
        uuid.UUID(str(episode_id)),
        idempotency_key=key,
        trigger="RETRY",
        parent_candidate_id=parent_candidate_id,
        retry_action=retry_action,
        creative_direction=resume_direction,
    )


def _run(session: Session, idempotency_key: str) -> PipelineRun | None:
    return session.scalar(select(PipelineRun).where(PipelineRun.idempotency_key == idempotency_key))


def _record_failure(
    session_factory: sessionmaker[Session],
    run_id: uuid.UUID,
    error_code: str,
    message: str,
) -> None:
    with session_factory() as session:
        run = session.get(PipelineRun, run_id)
        if run is None:
            return
        run.status = "FAILED"
        run.stage = run.stage or "AUTO_NEXT"
        run.error_code = run.error_code or error_code
        run.error_message = run.error_message or message[:1000]
        run.completed_at = datetime.now()
        sequence = session.query(PipelineRunEvent).filter(
            PipelineRunEvent.run_id == run_id
        ).count() + 1
        session.add(
            PipelineRunEvent(
                run_id=run_id,
                sequence=sequence,
                event_type="AUTO_NEXT_FAILED",
                previous_status="RUNNING",
                next_status="FAILED",
                payload_json={"error_code": error_code, "message": message[:1000]},
                actor_type="SYSTEM",
            )
        )
        session.commit()


def _record_command_failure(
    session_factory: sessionmaker[Session],
    idempotency_key: str,
    error_code: str,
    message: str,
    *,
    evidence: dict[str, Any] | None = None,
    retry_strategy: str = "RETRY_INITIAL_PLAN",
) -> None:
    """Persist Phase-B failure on the exact durable command, including no-run failures."""
    with session_factory() as session:
        command = session.scalar(
            select(ProductionCommand).where(
                ProductionCommand.idempotency_key == idempotency_key
            )
        )
        if command is None or command.status == "COMPLETE":
            return
        run = session.scalar(
            select(PipelineRun).where(PipelineRun.idempotency_key == idempotency_key)
        )
        if run is not None and command.pipeline_run_id is None:
            command.pipeline_run_id = run.id
        command.retryable = True
        command.retry_strategy = retry_strategy
        command.failure_evidence_json = dict(evidence or {})
        command.current_stage = command.current_stage or ProductionStage.FAILED.value
        command.checkpoint_json = {
            **dict(command.checkpoint_json or {}),
            "failed_stage": command.current_stage,
            "error_code": error_code,
            "retryable": True,
        }
        if isinstance(evidence, dict):
            attempts = evidence.get("attempts")
            if isinstance(attempts, list) and attempts:
                first = attempts[0] if isinstance(attempts[0], dict) else {}
                if isinstance(first.get("clip_spec"), dict):
                    command.checkpoint_json["initial_proposal"] = dict(first["clip_spec"])
                if isinstance(first.get("validation"), dict):
                    command.checkpoint_json["initial_validation"] = dict(first["validation"])
        touch_command(
            session,
            command,
            stage=command.current_stage,
            status="FAILED_RETRYABLE",
            error_code=error_code,
            safe_diagnostic=message,
            checkpoint={"failure_evidence": dict(evidence or {})},
            attempt=int(command.attempt_count or 1),
        )
        source_candidate_id = (command.target_snapshot_json or {}).get("source_candidate_id")
        if source_candidate_id:
            source_candidate = session.get(Candidate, uuid.UUID(str(source_candidate_id)))
            if source_candidate is not None:
                label = "APPROVED" if command.command_type == "ADVANCE_AFTER_APPROVAL" else "REJECTED"
                update_candidate_review_lifecycle(
                    session,
                    source_candidate,
                    status_text=f"{label} — NEXT GENERATION FAILED",
                    body=f"Next generation failed at {command.current_stage}: {message[:240]}",
                )
        session.commit()


def _set_command_stage(
    session_factory: sessionmaker[Session],
    idempotency_key: str,
    stage: str,
    *,
    checkpoint: dict[str, Any] | None = None,
    successful: bool = True,
) -> None:
    """Persist a Phase-B checkpoint before crossing an external boundary."""

    with session_factory() as session:
        command = session.scalar(
            select(ProductionCommand).where(
                ProductionCommand.idempotency_key == idempotency_key
            )
        )
        if command is not None and command.status not in {"FAILED", "COMPLETE"}:
            touch_command(
                session,
                command,
                stage=stage,
                status="RUNNING" if successful else "FAILED",
                checkpoint=checkpoint,
                error_code=None if successful else command.error_code,
                safe_diagnostic=None if successful else command.error_message,
            )
            session.commit()


def _failure_detail(exc: Exception) -> tuple[str, str, dict[str, Any]]:
    """Extract structured preparation/provider evidence without leaking secrets."""
    detail = getattr(exc, "detail", None)
    if not isinstance(detail, dict):
        return "AUTO_NEXT_FAILED", str(exc)[:4000], {}
    evidence_value = detail.get("planning_evidence")
    if not isinstance(evidence_value, dict):
        evidence_value = detail.get("evidence")
    evidence: dict[str, Any] = evidence_value if isinstance(evidence_value, dict) else {}
    error_code = str(detail.get("error_code") or "AUTO_NEXT_FAILED")
    message = str(detail.get("message") or exc)[:4000]
    # A provider transport error is more actionable than the enclosing
    # preparation stage, while the full planning evidence remains attached.
    attempts = evidence.get("attempts") if isinstance(evidence, dict) else None
    if isinstance(attempts, list):
        for attempt in reversed(attempts):
            provider = (attempt.get("response") or {}).get("provider_evidence") if isinstance(attempt, dict) else None
            if isinstance(provider, dict) and provider.get("http_status"):
                error_code = f"LLM_PROVIDER_HTTP_{provider['http_status']}"
                break
    return error_code, message, evidence


async def auto_produce_next(
    request: Any,
    episode_id: uuid.UUID,
    *,
    idempotency_key: str,
    creative_direction: str = "",
    seed: int | None = None,
    trigger: str = "AUTO",
    parent_candidate_id: uuid.UUID | None = None,
    retry_action: RetryAction | None = None,
) -> ContinuousProductionResult:
    """Plan and submit one next Candidate from canonical Episode authority.

    Preparation remains the existing transactional operation.  The second
    phase queues and submits only its newly prepared Candidate, so a restart
    can never make a PREPARED Candidate worker-eligible accidentally.
    """

    factory: sessionmaker[Session] = request.app.state.session_factory
    prepared_candidate_id: uuid.UUID | None = None
    with factory() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise RuntimeError("episode does not exist")
        effective_mode = normalize_automation_mode(
            (episode.settings_json or {}).get("automation_mode", "AUTO")
        )
        is_auto_trigger = trigger in {"AUTO", "AUTO_APPROVE", "AUTO_REJECT"}
        if is_auto_trigger and effective_mode != "AUTO":
            return ContinuousProductionResult(None, None, False, "MANUAL_WAITING")
        if effective_mode == "PAUSED":
            raise RuntimeError("episode is paused")
        if trigger not in {"AUTO_APPROVE", "AUTO_REJECT", "MANUAL", "RETRY", "AUTO"}:
            raise RuntimeError("unsupported production trigger")
        if is_auto_trigger:
            preflight = build_auto_preflight_evidence(
                session, episode, settings=getattr(request.app.state, "settings", None)
            )
            if preflight["operator_status"] not in {SAFE_TO_PLAN, TIGHT_BUT_ALLOWED_TO_PLAN}:
                raise RuntimeError(
                    "AUTO_PRODUCTION_PREFLIGHT_BLOCKED: "
                    f"{preflight['operator_status']} -- "
                    + "; ".join(preflight["reasons"])
                )
        command = session.scalar(
            select(ProductionCommand).where(ProductionCommand.idempotency_key == idempotency_key)
        )
        if command is None:
            command = ProductionCommand(
                episode_id=episode.id,
                project_id=episode.project_id,
                command_type="GENERATE_NEXT" if trigger != "AUTO_REJECT" else "REGENERATE",
                idempotency_key=idempotency_key,
                source=trigger,
                status="RUNNING",
                current_stage=ProductionStage.QUEUED.value,
                claimed_at=datetime.now(),
                attempt_count=1,
                last_transition_at=datetime.now(),
                scope_snapshot_json={
                    "project_id": str(episode.project_id),
                    "episode_id": str(episode.id),
                    "clip_id": None,
                    "candidate_id": None,
                },
            )
            session.add(command)
            session.flush()
        elif command.status == "COMPLETE":
            existing = _run(session, idempotency_key)
            return ContinuousProductionResult(
                existing.id if existing else None,
                existing.candidate_id if existing else None,
                bool(existing and existing.candidate_id),
                "COMPLETE",
            )
        elif command.status in {"FAILED", "FAILED_RETRYABLE", "PHASE_B_FAILED"} and trigger != "RETRY":
            raise RuntimeError("automatic production command failed; retry explicitly")
        else:
            if is_auto_trigger:
                compat_result = evaluate_resume_compatibility(
                    checkpoint_json=command.checkpoint_json,
                    current_last_canonical_clip_id=(
                        str(episode.last_canonical_clip_id)
                        if episode.last_canonical_clip_id
                        else None
                    ),
                )
                if not compat_result.may_resume:
                    raise RuntimeError(
                        "AUTO_CHECKPOINT_RESUME_BLOCKED: "
                        f"{compat_result.status} -- " + "; ".join(compat_result.reasons)
                    )
            stored_scope = dict(command.scope_snapshot_json or {})
            if stored_scope.get("episode_id") and str(stored_scope["episode_id"]) != str(episode.id):
                raise RuntimeError("SCOPE_AUTHORITY_MISMATCH: command belongs to another episode")
            if stored_scope.get("project_id") and str(stored_scope["project_id"]) != str(episode.project_id):
                raise RuntimeError("SCOPE_AUTHORITY_MISMATCH: command belongs to another project")
            if command.status in {"FAILED", "FAILED_RETRYABLE", "PHASE_B_FAILED"}:
                command.attempt_count = int(command.attempt_count or 0) + 1
            command.status = "RUNNING"
            command.claimed_at = datetime.now()
            command.current_stage = command.current_stage or ProductionStage.QUEUED.value
            command.error_code = None
            command.error_message = None
            command.failure_evidence_json = {}
            command.last_transition_at = datetime.now()
        try:
            target = resolve_next_production_target(
                session,
                episode_id,
                project_id=episode.project_id,
                runtime_first_enabled=resolve_runtime_first_enabled(request.app.state.settings),
            )
        except Exception as exc:
            command.status = "FAILED_RETRYABLE"
            command.current_stage = ProductionStage.QUEUED.value
            command.error_code = "TARGET_RESOLUTION_FAILED"
            command.error_message = str(exc)[:1000]
            command.retryable = True
            command.retry_strategy = "RETRY_TARGET_RESOLUTION"
            command.failure_evidence_json = {"error": str(exc)[:1000]}
            command.last_transition_at = datetime.now()
            session.commit()
            raise
        command.target_snapshot_json = {
            **dict(command.target_snapshot_json or {}),
            "production_target": target.snapshot(),
            "retry_action": retry_action.value if retry_action else None,
        }
        command.scope_snapshot_json = {
            **dict(command.scope_snapshot_json or {}),
            "project_id": str(episode.project_id),
            "episode_id": str(episode.id),
            "clip_id": str(target.target_clip_id) if target.target_clip_id else None,
            "beat_id": (target.story_position or {}).get("beat_id"),
            "candidate_id": str(command.candidate_id) if command.candidate_id else None,
        }
        command.current_stage = ProductionStage.TARGET_RESOLVED.value
        command.last_successful_stage = "TARGET_RESOLVED"
        command.last_transition_at = datetime.now()
        if (target.story_position or {}).get("status") == "EPISODE_COMPLETE":
            command.status = "COMPLETE"
            command.current_stage = "EPISODE_COMPLETE"
            command.last_successful_stage = "EPISODE_COMPLETE"
            command.result_json = {
                **dict(command.result_json or {}),
                "status": "EPISODE_COMPLETE",
                "message": "Episode production target reached; all story beats completed.",
            }
            command.completed_at = datetime.now()
            session.commit()
            return ContinuousProductionResult(
                run_id=None,
                candidate_id=None,
                render_submitted=False,
                status="EPISODE_COMPLETE",
            )

        existing_checkpoint = dict(command.checkpoint_json or {})
        # LF2-R4T-F15-A: stamp compatibility ONCE, immutably, the first time
        # this command reaches TARGET_RESOLVED. Never overwritten on a
        # subsequent retry of the SAME command -- the stamp must keep
        # answering "was this command safe when it was first created", not
        # get silently refreshed to match whatever is current right now.
        compatibility = existing_checkpoint.get("compatibility")
        if not isinstance(compatibility, dict):
            compatibility = build_checkpoint_compatibility_stamp(
                last_canonical_clip_id=(
                    str(target.last_canonical_clip_id) if target.last_canonical_clip_id else None
                ),
                target_clip_id=str(target.target_clip_id) if target.target_clip_id else None,
                target_beat_id=(target.story_position or {}).get("beat_id"),
                workflow_profile_key=target.selection.profile.key,
            )
        command.checkpoint_json = {
            **existing_checkpoint,
            "target": target.snapshot(),
            "compatibility": compatibility,
        }
        recover_stale_pipeline_runs(
            session, episode_id=episode_id, target_clip_index=target.clip_index
        )
        active_runs = list(
            session.scalars(
                select(PipelineRun).where(
                    PipelineRun.episode_id == episode_id,
                    PipelineRun.status == "RUNNING",
                )
            )
        )
        for candidate_run in active_runs:
            if candidate_run.idempotency_key == idempotency_key:
                continue
            if is_pipeline_run_authoritatively_active(
                candidate_run,
                session,
                target_clip_index=target.clip_index,
            ):
                raise RuntimeError("another production run is already active")
        existing = _run(session, idempotency_key)
        if existing is not None:
            if existing.stage == "RENDER_SUBMITTED" and existing.candidate_id is not None:
                return ContinuousProductionResult(existing.id, existing.candidate_id, True, "SUBMITTED")
            if existing.status == "RUNNING" and existing.candidate_id is None and trigger != "RETRY":
                return ContinuousProductionResult(existing.id, existing.candidate_id, False, "STARTED")
            if existing.status in {"FAILED", "FAILED_RETRYABLE", "PHASE_B_FAILED"}:
                if trigger != "RETRY":
                    raise RuntimeError("automatic production run already failed; retry explicitly")
                existing.status = "RUNNING"
                existing.error_code = None
                existing.error_message = None
                existing.completed_at = None
                # These fields exist in newer installations; old mapped
                # PipelineRun rows remain resumable without requiring a
                # destructive schema rewrite in this compatibility path.
                if hasattr(existing, "retryable"):
                    existing.retryable = True
                if hasattr(existing, "last_transition_at"):
                    existing.last_transition_at = datetime.now()
                session.commit()
            prepared_candidate_id = existing.candidate_id
        if prepared_candidate_id is None:
            command_candidate = session.scalar(
                select(Candidate).where(
                    Candidate.production_command_key == idempotency_key
                )
            )
            if command_candidate is not None:
                prepared_candidate_id = command_candidate.id
        session.commit()

    # Imports are intentionally local: planning owns the provider lifecycle and
    # imports this module from review orchestration.
    from h3_studio.api.routes.planning import AutoPrepareNextRequest, auto_prepare_next_candidate
    from h3_studio.integrations.comfyui.client import ComfyUIClient
    from h3_studio.integrations.runtime.controller import RuntimeMode
    from h3_studio.production.candidate_generation import (
        queue_prepared_candidate_generation,
        restore_prepared_candidate_generation,
        submit_prepared_candidate_generation,
    )

    payload = AutoPrepareNextRequest(
        creative_direction=creative_direction,
        seed=seed if seed is not None else secrets.randbelow(2**63),
        output_prefix="h3_studio/candidates",
        latent_prefix="h3_studio/latents",
        idempotency_key=idempotency_key,
        parent_candidate_id=parent_candidate_id,
        retry_action=retry_action,
    )
    try:
        if prepared_candidate_id is None:
            _set_command_stage(factory, idempotency_key, ProductionStage.STORY_PACKET_BUILT)
            prepared = await auto_prepare_next_candidate(episode_id, payload, request)
            prepared_candidate_id = prepared.candidate_id
            _set_command_stage(
                factory,
                idempotency_key,
                ProductionStage.CLIPSPEC_READY,
                checkpoint={"candidate_id": str(prepared_candidate_id)},
            )
            _set_command_stage(
                factory,
                idempotency_key,
                ProductionStage.CANDIDATE_PERSISTED,
                checkpoint={"candidate_id": str(prepared_candidate_id)},
            )
        settings = request.app.state.settings
        runtime_service = getattr(request.app.state, "runtime_service", None)
        if runtime_service is not None:
            _set_command_stage(factory, idempotency_key, ProductionStage.LLM_RELEASE)
            runtime_status = await runtime_service.status()
            if runtime_status.mode is not RuntimeMode.RENDER or runtime_status.switching:
                await runtime_service.switch(RuntimeMode.RENDER)
            _set_command_stage(factory, idempotency_key, ProductionStage.COMFYUI_READY)
        with factory() as session:
            assert prepared_candidate_id is not None
            # A failed ComfyUI submission leaves the durable Candidate/Job in
            # QUEUED.  Retry must resume that exact render boundary instead of
            # trying to authorize it a second time (which previously made
            # Retry appear to do nothing).  A fresh preparation is still
            # PREPARED and receives the one normal authorization transition.
            existing_candidate = session.get(Candidate, prepared_candidate_id)
            if existing_candidate is None:
                raise RuntimeError("prepared production candidate no longer exists")
            if existing_candidate.status.value == "PREPARED":
                queue_prepared_candidate_generation(session, prepared_candidate_id)
            elif existing_candidate.status.value in {"GENERATING", "RENDERED", "REVIEW_PENDING"}:
                # The external submission may already have committed before a
                # worker/request interruption.  Reuse the existing run and
                # let the render worker reconcile it; never submit a second
                # ComfyUI job for the same durable Candidate.
                if existing is not None:
                    return ContinuousProductionResult(
                        existing.id,
                        existing_candidate.id,
                        True,
                        "SUBMITTED",
                    )
                raise RuntimeError("production candidate is already active without a pipeline run")
            elif existing_candidate.status.value not in {"QUEUED"}:
                raise RuntimeError(
                    "production candidate cannot resume render from "
                    f"{existing_candidate.status.value}"
                )
            restored = restore_prepared_candidate_generation(session, prepared_candidate_id)

            # Batch K pre-H3 reliability gate: aggregate already-computed
            # results (never a second validation implementation) into one
            # go/no-go check immediately before the real ComfyUI submission.
            # PREVENTABLE_PLAN_ERROR_REACHES_H3 must stay FALSE.
            resource_owner_reconciled = True
            comfyui_available = True
            if runtime_service is not None:
                # Returns True only when it had to correct a stale
                # ownership; either outcome means the owner is now
                # reconciled by the time this gate runs.
                runtime_service.reconcile_render_ownership(session)
                try:
                    latest_status = await runtime_service.status()
                    comfyui_available = bool(latest_status.comfyui_available)
                except Exception:
                    comfyui_available = False
            current_predecessor_clip = (
                session.get(Clip, target.last_canonical_clip_id)
                if target.last_canonical_clip_id
                else None
            )
            readiness = evaluate_pre_h3_readiness(
                candidate_status=existing_candidate.status.value,
                canonical_predecessor_candidate_id=(
                    str(current_predecessor_clip.canonical_candidate_id)
                    if current_predecessor_clip is not None
                    and current_predecessor_clip.canonical_candidate_id
                    else None
                ),
                expected_canonical_predecessor_candidate_id=(
                    str(target.last_canonical_candidate_id)
                    if target.last_canonical_candidate_id
                    else None
                ),
                resource_owner_reconciled=resource_owner_reconciled,
                comfyui_available=comfyui_available,
            )
            if not readiness.ready:
                raise RuntimeError(
                    "PRE_H3_GATE_FAILED: " + "; ".join(readiness.reasons)
                )

            _set_command_stage(factory, idempotency_key, ProductionStage.RENDER_AUTHORIZED)
            _set_command_stage(factory, idempotency_key, ProductionStage.SUBMITTING)
            async with ComfyUIClient(
                settings.comfyui_base_url,
                timeout_sec=settings.comfyui_timeout_sec,
            ) as client:
                await submit_prepared_candidate_generation(
                    session, client, restored,
                    comfyui_root=settings.resolved_h3_compatibility_root,
                )
            run = session.scalar(select(PipelineRun).where(PipelineRun.idempotency_key == idempotency_key))
            if run is None:
                raise RuntimeError("automatic production run was not persisted")
            run.stage = "RENDER_SUBMITTED"
            run.status = "RUNNING"
            run.candidate_id = prepared_candidate_id
            run.clip_id = restored.candidate.clip_id
            command = session.scalar(
                select(ProductionCommand).where(ProductionCommand.idempotency_key == idempotency_key)
            )
            if command is not None:
                source_candidate_id = (command.target_snapshot_json or {}).get("source_candidate_id")
                command.pipeline_run_id = run.id
                # candidate_id is the target Candidate once it exists; the
                # immutable source decision Candidate remains in
                # target_snapshot_json.source_candidate_id.
                command.candidate_id = prepared_candidate_id
                command.current_stage = "RENDER_SUBMITTED"
                # Submission is not completion.  Keep the command durable and
                # retryable until the render worker records REVIEW_PENDING (or
                # a terminal failure).  This is what makes a restart between
                # /prompt and review recoverable without rerunning Phase A.
                command.status = "RUNNING"
                command.completed_at = None
                command.retryable = True
                command.result_json = {
                    **dict(command.result_json or {}),
                    "prepared_candidate_id": str(prepared_candidate_id),
                    "phase_b_state": "RENDER_SUBMITTED",
                }
                if source_candidate_id:
                    source_candidate = session.get(Candidate, uuid.UUID(str(source_candidate_id)))
                    if source_candidate is not None:
                        label = "APPROVED" if command.command_type == "ADVANCE_AFTER_APPROVAL" else "REJECTED"
                        update_candidate_review_lifecycle(
                            session,
                            source_candidate,
                            status_text=f"{label} — NEXT GENERATION QUEUED",
                            body=f"Next generation submitted for rendering. Candidate {prepared_candidate_id} is pending review.",
                        )
            sequence = session.query(PipelineRunEvent).filter(
                PipelineRunEvent.run_id == run.id
            ).count() + 1
            session.add(
                PipelineRunEvent(
                    run_id=run.id,
                    sequence=sequence,
                    event_type="AUTO_NEXT_RENDER_SUBMITTED",
                    previous_status="RUNNING",
                    next_status="RUNNING",
                    payload_json={"candidate_id": str(prepared_candidate_id)},
                    actor_type="SYSTEM",
                )
            )
            session.commit()
            return ContinuousProductionResult(run.id, prepared_candidate_id, True, "SUBMITTED")
    except Exception as exc:
        with factory() as session:
            run = _run(session, idempotency_key)
            run_id = run.id if run is not None else uuid.uuid4()
        if run is not None:
            _record_failure(factory, run_id, "AUTO_NEXT_FAILED", str(exc))
        error_code, message, evidence = _failure_detail(exc)
        _record_command_failure(
            factory,
            idempotency_key,
            error_code,
            message,
            evidence=evidence,
            retry_strategy=(
                "RESUME_CANDIDATE"
                if prepared_candidate_id is not None
                else "RETRY_INITIAL_PLAN"
            ),
        )
        raise
