"""Shared durable production-stage vocabulary and checkpoint helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import ProductionCommand, ProductionCommandStageEvent


class ProductionStage(StrEnum):
    QUEUED = "QUEUED"
    RESOURCE_WAIT = "RESOURCE_WAIT"
    LLM_START = "LLM_START"
    # F9 Section 6: durable checkpoint for "LLM process/connection verified
    # healthy", distinct from LLM_START (process launch requested).
    LLM_READY = "LLM_READY"
    PLANNING = "PLANNING"
    VALIDATING = "VALIDATING"
    DIALOGUE_FIT = "DIALOGUE_FIT"
    REFERENCE_STAGING = "REFERENCE_STAGING"
    LLM_RELEASE = "LLM_RELEASE"
    COMFYUI_READY = "COMFYUI_READY"
    INJECTING = "INJECTING"
    SUBMITTING = "SUBMITTING"
    RENDERING = "RENDERING"
    # F9 Section 6: durable checkpoint for "ComfyUI render finished", before
    # artifact collection/QC — distinct from COLLECTING/POST_RENDER_QC.
    RENDER_COMPLETE = "RENDER_COMPLETE"
    COLLECTING = "COLLECTING"
    POST_RENDER_QC = "POST_RENDER_QC"
    REVIEW_PENDING = "REVIEW_PENDING"
    FAILED = "FAILED"
    # F9 Section 6: durable stage form of the two failure classes that
    # previously existed only as ``ProductionCommand.status`` strings —
    # lets a stage-level query distinguish a bounded-retry failure from a
    # terminal one without inspecting status separately.
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_BLOCKING = "FAILED_BLOCKING"
    RECOVERABLE = "RECOVERABLE"
    COMPLETE = "COMPLETE"
    # Durable checkpoints retained for the planning/queue boundary.  These
    # are intentionally explicit rather than hidden in free-form strings so
    # restart recovery can choose the earliest safe checkpoint.
    TARGET_RESOLVED = "TARGET_RESOLVED"
    STORY_PACKET_BUILT = "STORY_PACKET_BUILT"
    CLIPSPEC_READY = "CLIPSPEC_READY"
    CANDIDATE_PERSISTED = "CANDIDATE_PERSISTED"
    RENDER_AUTHORIZED = "RENDER_AUTHORIZED"
    SUBMIT_RENDER = "SUBMIT_RENDER"
    RENDER_SUBMITTED = "RENDER_SUBMITTED"
    PHASE_A_COMMITTED = "PHASE_A_COMMITTED"
    COMMAND_CLAIMED = "COMMAND_CLAIMED"


STAGE_ALIASES: dict[str, ProductionStage] = {
    "BUILD_STORY_PACKET": ProductionStage.STORY_PACKET_BUILT,
    "LLM_RESOURCE_RELEASE": ProductionStage.LLM_RELEASE,
    "COMFYUI_RESOURCE_ACQUIRE": ProductionStage.COMFYUI_READY,
    "SUBMIT_RENDER": ProductionStage.SUBMITTING,
    "RENDER_SUBMITTED": ProductionStage.RENDERING,
}


def canonical_stage(stage: str | ProductionStage | None) -> str | None:
    """Normalize legacy stage labels at the durable command boundary."""

    if stage is None:
        return None
    value = stage.value if isinstance(stage, ProductionStage) else str(stage)
    alias = STAGE_ALIASES.get(value)
    if alias is not None:
        return alias.value
    if value in ProductionStage._value2member_map_:
        return ProductionStage(value).value
    return value


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def touch_command(
    session: Session,
    command: ProductionCommand,
    *,
    stage: str | ProductionStage | None = None,
    checkpoint: dict[str, Any] | None = None,
    status: str = "RUNNING",
    error_code: str | None = None,
    safe_diagnostic: str | None = None,
    attempt: int | None = None,
) -> ProductionCommand:
    """Atomically persist a stage heartbeat/checkpoint and an append-only event."""

    now = utcnow()
    stage_value = canonical_stage(stage) if stage is not None else canonical_stage(command.current_stage)
    changed_stage = stage_value is not None and stage_value != command.current_stage
    command.status = status
    if stage_value is not None:
        command.current_stage = stage_value
    if changed_stage or command.stage_started_at is None:
        command.stage_started_at = now
    command.heartbeat_at = now
    command.last_transition_at = now
    if checkpoint:
        command.checkpoint_json = {**dict(command.checkpoint_json or {}), **checkpoint}
    if status in {"RUNNING", "REVIEW_PENDING", "COMPLETE"} and stage_value:
        command.last_successful_stage = stage_value
    if error_code:
        command.error_code = error_code
    if safe_diagnostic:
        command.error_message = safe_diagnostic[:4000]

    sequence = (
        session.query(ProductionCommandStageEvent)
        .filter(ProductionCommandStageEvent.command_id == command.id)
        .count()
        + 1
    )
    session.add(
        ProductionCommandStageEvent(
            command_id=command.id,
            sequence=sequence,
            stage=stage_value or "UNKNOWN",
            status=status,
            attempt=int(attempt if attempt is not None else command.attempt_count or 1),
            started_at=command.stage_started_at,
            completed_at=now
            if status in {
                "REVIEW_PENDING",
                "COMPLETE",
                "FAILED",
                "FAILED_RETRYABLE",
                "PHASE_B_FAILED",
                "RECOVERABLE",
            }
            else None,
            error_code=error_code,
            safe_diagnostic=(safe_diagnostic or "")[:1000] or None,
            idempotency_key=f"{command.idempotency_key}:{stage_value or 'heartbeat'}:{sequence}",
            evidence_json=dict(checkpoint or {}),
        )
    )
    return command


def mark_recoverable(
    session: Session,
    command: ProductionCommand,
    *,
    error_code: str,
    diagnostic: str,
    checkpoint: dict[str, Any] | None = None,
) -> ProductionCommand:
    command.retryable = True
    command.retry_strategy = "RESUME_CHECKPOINT"
    return touch_command(
        session,
        command,
        stage=ProductionStage.RECOVERABLE,
        status="RECOVERABLE",
        checkpoint=checkpoint,
        error_code=error_code,
        safe_diagnostic=diagnostic,
    )
