"""Production command recovery authority and retirement domain rules.

Pre-Phase-B Remediation G:
Superseded Production Command Retirement.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, ProductionCommand
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.stages import ProductionStage, touch_command

if TYPE_CHECKING:
    from h3_studio.production.next_target import NextProductionTarget


def resolve_command_target_clip_index(cmd: ProductionCommand, session: Session) -> int | None:
    """Resolve the intended target clip_index for a ProductionCommand."""
    snapshot = dict(cmd.target_snapshot_json or {})

    for key in ("save_clip_index", "target_clip_index", "clip_index", "target_clip_number"):
        val = snapshot.get(key)
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    prod_target = snapshot.get("production_target")
    if isinstance(prod_target, dict):
        for key in ("clip_index", "target_clip_number", "save_clip_index"):
            val = prod_target.get(key)
            if val is not None:
                try:
                    return int(val)
                except (ValueError, TypeError):
                    pass

    checkpoint = dict(cmd.checkpoint_json or {})
    chk_target = checkpoint.get("target")
    if isinstance(chk_target, dict):
        val = chk_target.get("clip_index")
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    pkt = (
        checkpoint.get("planning_evidence", {})
        .get("planning", {})
        .get("packet", {})
    )
    if isinstance(pkt, dict):
        val = pkt.get("clip_index")
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    source_id = snapshot.get("source_candidate_id")
    if source_id:
        try:
            src_cand = session.get(Candidate, uuid.UUID(str(source_id)))
            if src_cand is not None and src_cand.clip is not None:
                if cmd.command_type == "ADVANCE_AFTER_APPROVAL":
                    return src_cand.clip.clip_index + 1
                return src_cand.clip.clip_index
        except (ValueError, TypeError):
            pass

    if cmd.candidate_id:
        try:
            cand = session.get(Candidate, cmd.candidate_id)
            if cand is not None and cand.clip is not None:
                return cand.clip.clip_index
        except (ValueError, TypeError):
            pass

    next_clip_id = snapshot.get("next_clip_id") or snapshot.get("target_clip_id") or snapshot.get("clip_id")
    if next_clip_id:
        try:
            target_clip_obj = session.get(Clip, uuid.UUID(str(next_clip_id)))
            if target_clip_obj is not None:
                return target_clip_obj.clip_index
        except (ValueError, TypeError):
            pass

    return None


def is_command_recovery_authoritative(
    cmd: ProductionCommand,
    episode: Episode,
    target: NextProductionTarget | None,
    session: Session,
    *,
    all_commands: list[ProductionCommand] | None = None,
) -> bool:
    """Determine whether a ProductionCommand is authoritative to drive recovery (RESUME_PRODUCTION).

    A recoverable command may drive RESUME_PRODUCTION only when ALL required
    ownership and target lineage conditions still hold.
    """
    # 1. Episode authority
    if cmd.episode_id != episode.id:
        return False

    # 2. Status & non-terminal lifecycle check
    if not cmd.retryable:
        return False
    if cmd.status not in (
        "RECOVERABLE",
        "FAILED_RETRYABLE",
        "PHASE_B_FAILED",
        "RUNNING",
        "STARTED",
        "PENDING",
        "PHASE_A_COMMITTED",
    ):
        return False
    if cmd.current_stage in ("SUPERSEDED", "COMPLETE"):
        return False
    if cmd.error_code == "SUPERSEDED_BY_CANONICAL_PROMOTION":
        return False

    # 3. Resolve effective target attributes (tolerating unmaterialized/error targets in test harnesses)
    accepted_clip_indices = [
        c.clip_index for c in episode.clips if c.status == ClipStatus.ACCEPTED
    ]
    max_accepted_index = max(accepted_clip_indices) if accepted_clip_indices else 0
    effective_target_index = target.clip_index if target is not None else (max_accepted_index + 1)
    effective_target_clip_id = target.clip_id if target is not None else None
    if effective_target_clip_id is None:
        t_clip = next((c for c in episode.clips if c.clip_index == effective_target_index), None)
        effective_target_clip_id = t_clip.id if t_clip is not None else None

    effective_last_canonical_candidate_id = target.last_canonical_candidate_id if target is not None else None
    if effective_last_canonical_candidate_id is None:
        last_clip = next((c for c in episode.clips if c.clip_index == max_accepted_index), None)
        effective_last_canonical_candidate_id = last_clip.canonical_candidate_id if last_clip is not None else None

    # 4. Intended clip slot must be resolvable, unresolved, and match effective target
    cmd_target_index = resolve_command_target_clip_index(cmd, session)
    if cmd_target_index is None:
        return False

    if cmd_target_index <= max_accepted_index:
        # Intended clip slot has already been resolved and accepted into canon
        return False

    if cmd_target_index != effective_target_index:
        # Intended target does not match current target
        return False

    # 5. Target Clip ID check (if target clip exists in DB)
    snapshot = dict(cmd.target_snapshot_json or {})
    cmd_clip_id = (
        snapshot.get("next_clip_id")
        or snapshot.get("target_clip_id")
        or snapshot.get("clip_id")
    )
    if not cmd_clip_id and isinstance(snapshot.get("production_target"), dict):
        cmd_clip_id = snapshot["production_target"].get("clip_id")

    if effective_target_clip_id is not None:
        target_clip = session.get(Clip, effective_target_clip_id)
        if target_clip is None or target_clip.status == ClipStatus.ACCEPTED:
            return False
        if cmd_clip_id is not None and str(cmd_clip_id) != str(effective_target_clip_id):
            return False
    elif cmd_clip_id is not None:
        try:
            referenced_clip = session.get(Clip, uuid.UUID(str(cmd_clip_id)))
            if referenced_clip is not None and referenced_clip.status == ClipStatus.ACCEPTED:
                return False
        except (ValueError, TypeError):
            return False

    # 6. Predecessor canonical lineage check (for ADVANCE_AFTER_APPROVAL)
    if cmd.command_type == "ADVANCE_AFTER_APPROVAL":
        source_id = snapshot.get("source_candidate_id")
        if source_id:
            if (
                effective_last_canonical_candidate_id is None
                or str(source_id) != str(effective_last_canonical_candidate_id)
            ):
                return False
            try:
                src_cand = session.get(Candidate, uuid.UUID(str(source_id)))
            except (ValueError, TypeError):
                return False
            if (
                src_cand is None
                or src_cand.status != CandidateStatus.APPROVED
                or src_cand.superseded_at is not None
            ):
                return False
            if src_cand.clip is None or src_cand.clip.canonical_candidate_id != src_cand.id:
                return False
            # If predecessor clip was accepted after command creation, the command predates this canonical promotion
            if (
                src_cand.clip.accepted_at is not None
                and cmd.created_at is not None
                and cmd.created_at < src_cand.clip.accepted_at
            ):
                return False
        elif effective_last_canonical_candidate_id is not None:
            return False

    # 7. Checkpoint lineage check
    checkpoint = dict(cmd.checkpoint_json or {})
    chk_target = checkpoint.get("target")
    if isinstance(chk_target, dict):
        chk_last_canon = chk_target.get("last_canonical_candidate_id")
        if (
            chk_last_canon
            and effective_last_canonical_candidate_id is not None
            and str(chk_last_canon) != str(effective_last_canonical_candidate_id)
        ):
            return False

    # 8. Candidate-bound command checks
    if cmd.candidate_id:
        try:
            cand = session.get(Candidate, cmd.candidate_id)
        except (ValueError, TypeError):
            cand = None
        if (
            cand is None
            or cand.superseded_at is not None
            or cand.status in (
                CandidateStatus.REJECTED,
                CandidateStatus.ABORTED,
                CandidateStatus.FAILED,
                CandidateStatus.APPROVED,
            )
        ):
            return False
        if (
            cand.clip is None
            or cand.clip.clip_index != effective_target_index
            or cand.clip.status == ClipStatus.ACCEPTED
        ):
            return False

    if cmd.command_type == "REGENERATE_AFTER_REJECTION":
        src_id = snapshot.get("source_candidate_id")
        if src_id:
            try:
                src_cand = session.get(Candidate, uuid.UUID(str(src_id)))
            except (ValueError, TypeError):
                src_cand = None
            if src_cand is None or src_cand.clip is None:
                return False
            if (
                src_cand.clip.clip_index != effective_target_index
                or src_cand.clip.status == ClipStatus.ACCEPTED
            ):
                return False
            if src_cand.clip.canonical_candidate_id is not None:
                return False

    # 9. Replacement check: no newer production command targeting this slot or later
    if all_commands is None:
        all_commands = list(
            session.scalars(
                select(ProductionCommand)
                .where(ProductionCommand.episode_id == episode.id)
                .order_by(ProductionCommand.created_at.desc())
            )
        )
    for other in all_commands:
        if other.id == cmd.id or other.command_type in ("APPROVE", "REJECT"):
            continue
        if (
            other.created_at is not None
            and cmd.created_at is not None
            and other.created_at > cmd.created_at
        ):
            other_target_idx = resolve_command_target_clip_index(other, session)
            if other_target_idx is not None and other_target_idx >= effective_target_index:
                return False

    return True


def retire_superseded_production_commands_on_approval(
    session: Session,
    episode: Episode,
    approved_clip: Clip,
    approved_candidate: Candidate,
) -> list[ProductionCommand]:
    """Retire outstanding recoverable/in-flight commands superseded by canonical promotion."""
    outstanding = list(
        session.scalars(
            select(ProductionCommand).where(
                ProductionCommand.episode_id == episode.id,
                ProductionCommand.retryable.is_(True),
                ProductionCommand.status.in_(
                    (
                        "RECOVERABLE",
                        "FAILED_RETRYABLE",
                        "PHASE_B_FAILED",
                        "RUNNING",
                        "STARTED",
                        "PENDING",
                        "PHASE_A_COMMITTED",
                    )
                ),
            )
        )
    )

    retired: list[ProductionCommand] = []
    for cmd in outstanding:
        if cmd.command_type in ("APPROVE", "REJECT"):
            continue
        target_idx = resolve_command_target_clip_index(cmd, session)
        is_superseded = False

        if target_idx is not None:
            if target_idx <= approved_clip.clip_index:
                # Resolved by this or an earlier approved clip
                is_superseded = True
            elif (
                target_idx == approved_clip.clip_index + 1
                and cmd.command_type == "ADVANCE_AFTER_APPROVAL"
            ):
                snapshot = dict(cmd.target_snapshot_json or {})
                source_id = snapshot.get("source_candidate_id")
                if str(source_id) != str(approved_candidate.id) or (
                    approved_clip.accepted_at
                    and cmd.created_at
                    and cmd.created_at < approved_clip.accepted_at
                ):
                    is_superseded = True
        elif approved_clip.accepted_at and cmd.created_at and cmd.created_at < approved_clip.accepted_at:
            # Cannot resolve target index and predates this approval
            is_superseded = True

        if is_superseded:
            cmd.retryable = False
            touch_command(
                session,
                cmd,
                stage=ProductionStage.FAILED,
                status="FAILED",
                error_code="SUPERSEDED_BY_CANONICAL_PROMOTION",
                safe_diagnostic=(
                    f"Command superseded by canonical promotion of Clip "
                    f"{approved_clip.clip_index} Candidate {approved_candidate.candidate_number}."
                ),
            )
            if episode.active_production_command_id == cmd.id:
                episode.active_production_command_id = None
                episode.active_production_command_kind = None
            retired.append(cmd)

    return retired
