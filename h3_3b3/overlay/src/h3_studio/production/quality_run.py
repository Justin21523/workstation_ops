"""Durable F11 production-quality run ledger helpers."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, ProductionQualityDecision, ProductionQualityRun
from h3_studio.production.failure_router import failure_domain_for_code
from h3_studio.production.qc_policy import QC_POLICY_VERSION, AutopilotMode, QCPolicyProfile


def get_or_create_quality_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    episode_id: uuid.UUID,
    mode: AutopilotMode,
    policy_profile: QCPolicyProfile,
    run_key: str | None = None,
    max_decisions: int = 20,
    max_consecutive_failures: int = 3,
) -> ProductionQualityRun:
    if run_key is not None:
        existing = session.scalar(
            select(ProductionQualityRun).where(ProductionQualityRun.run_key == run_key)
        )
        if existing is not None:
            return existing
        key = run_key
    else:
        # A stopped run is immutable history, not a lease for a later run.
        # Re-enabling an Episode must receive a fresh durable run while
        # concurrent callers still converge on the one RUNNING run.
        existing = session.scalar(
            select(ProductionQualityRun)
            .where(
                ProductionQualityRun.project_id == project_id,
                ProductionQualityRun.episode_id == episode_id,
                ProductionQualityRun.mode == mode.value,
                ProductionQualityRun.policy_profile == policy_profile.value,
                ProductionQualityRun.status == "RUNNING",
            )
            .order_by(ProductionQualityRun.created_at.desc())
        )
        if existing is not None:
            return existing
        key = f"autopilot:{episode_id}:{mode.value}:{policy_profile.value}:{uuid.uuid4()}"
    run = ProductionQualityRun(
        run_key=key,
        project_id=project_id,
        episode_id=episode_id,
        mode=mode.value,
        policy_profile=policy_profile.value,
        policy_version=QC_POLICY_VERSION,
        status="RUNNING",
        max_decisions=max(1, max_decisions),
        max_consecutive_failures=max(1, max_consecutive_failures),
        metrics_json={},
    )
    session.add(run)
    session.flush()
    return run


def stop_quality_run(session: Session, run: ProductionQualityRun, *, reason: str) -> None:
    run.status = "STOPPED"
    run.stop_reason = reason
    run.ended_at = datetime.now(UTC)
    session.flush()


def record_quality_decision(
    session: Session,
    *,
    run: ProductionQualityRun,
    candidate: Candidate,
    decision: str,
    overall_status: str,
    reason_codes: tuple[str, ...],
    retry_action: str | None = None,
    review_command_id: uuid.UUID | None = None,
    result: dict[str, Any] | None = None,
) -> ProductionQualityDecision:
    decision_key = f"{run.id}:{candidate.id}:{decision}"
    existing = session.scalar(
        select(ProductionQualityDecision).where(
            ProductionQualityDecision.candidate_id == candidate.id,
            ProductionQualityDecision.decision_key == decision_key,
        )
    )
    if existing is not None:
        return existing
    sequence = int(
        session.scalar(
            select(func.count(ProductionQualityDecision.id)).where(
                ProductionQualityDecision.run_id == run.id
            )
        )
        or 0
    ) + 1
    normalized_result = dict(result or {})
    failure_domains: list[str] = []
    unclassified_codes: list[str] = []
    for code in reason_codes:
        domain = failure_domain_for_code(code)
        if domain is None:
            unclassified_codes.append(code)
        elif domain.value not in failure_domains:
            failure_domains.append(domain.value)
    # The rollup is additive evidence. Existing result fields are retained,
    # while unknown codes remain visible instead of being forced into a
    # misleading category.
    normalized_result["failure_domains"] = failure_domains
    normalized_result["unclassified_failure_codes"] = unclassified_codes

    row = ProductionQualityDecision(
        run_id=run.id,
        sequence=sequence,
        decision_key=decision_key,
        project_id=candidate.clip.episode.project_id,
        episode_id=candidate.clip.episode_id,
        clip_id=candidate.clip_id,
        candidate_id=candidate.id,
        candidate_status_before=str(candidate.status.value if hasattr(candidate.status, "value") else candidate.status),
        decision=decision,
        policy_profile=run.policy_profile,
        overall_status=overall_status,
        reason_codes_json=list(reason_codes),
        retry_action=retry_action,
        review_command_id=review_command_id,
        result_json=normalized_result,
    )
    session.add(row)
    session.flush()
    _refresh_metrics(session, run)
    return row


def _refresh_metrics(session: Session, run: ProductionQualityRun) -> None:
    decisions = list(
        session.scalars(
            select(ProductionQualityDecision).where(ProductionQualityDecision.run_id == run.id)
        )
    )
    approved = sum(1 for item in decisions if item.decision == "AUTO_APPROVE")
    rejected = sum(1 for item in decisions if item.decision == "AUTO_REJECT")
    held = sum(1 for item in decisions if item.decision == "HOLD_FOR_HUMAN")
    blocked = sum(1 for item in decisions if item.decision == "SYSTEM_BLOCKED")
    domain_counts = {
        "SOFTWARE_PLANNING_FAILURE": 0,
        "H3_MODEL_ADHERENCE_FAILURE": 0,
    }
    unclassified = 0
    action_by_domain: dict[str, dict[str, int]] = {
        domain: {}
        for domain in domain_counts
    }
    for item in decisions:
        codes = [str(code) for code in (item.reason_codes_json or [])]
        seen_domains: set[str] = set()
        for code in codes:
            domain = failure_domain_for_code(code)
            if domain is None:
                unclassified += 1
                continue
            domain_name = domain.value
            if domain_name in seen_domains:
                continue
            seen_domains.add(domain_name)
            domain_counts[domain_name] += 1
            actions = action_by_domain[domain_name]
            actions[item.decision] = actions.get(item.decision, 0) + 1
    total = len(decisions)
    run.metrics_json = {
        "decisions": total,
        "auto_approved": approved,
        "auto_rejected": rejected,
        "human_held": held,
        "system_blocked": blocked,
        "rerolls": sum(1 for item in decisions if item.retry_action == "REROLL"),
        "rewrites": sum(1 for item in decisions if item.retry_action == "REWRITE"),
        "speaker_fixes": sum(1 for item in decisions if item.retry_action == "SPEAKER_FIX_5CTX"),
        "software_planning_failures": domain_counts["SOFTWARE_PLANNING_FAILURE"],
        "software_planning_failure_rate": (
            domain_counts["SOFTWARE_PLANNING_FAILURE"] / total if total else 0.0
        ),
        "h3_model_adherence_failures": domain_counts["H3_MODEL_ADHERENCE_FAILURE"],
        "h3_model_adherence_failure_rate": (
            domain_counts["H3_MODEL_ADHERENCE_FAILURE"] / total if total else 0.0
        ),
        "unclassified_failures": unclassified,
        "unclassified_failure_count": unclassified,
        "actions_by_failure_domain": action_by_domain,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    if len(decisions) >= run.max_decisions and run.status == "RUNNING":
        stop_quality_run(session, run, reason="MAX_DECISIONS_REACHED")


__all__ = [
    "get_or_create_quality_run",
    "record_quality_decision",
    "stop_quality_run",
]
