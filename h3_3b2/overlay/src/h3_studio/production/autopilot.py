"""Episode-scoped automatic QC review and continuous production.

Autopilot is deliberately opt-in.  It is a durable review client, not a
second approval implementation: every decision goes through
``ReviewCommandService`` and is recorded as explicit ``AUTOMATED_QC`` review
evidence.  Missing evidence pauses the episode; it is never treated as PASS.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.models import (
    Candidate,
    CandidateQualityReportRecord,
    Clip,
    Episode,
    ProductionCommand,
    QCJob,
)
from h3_studio.domain.enums import CandidateStatus, RetryAction
from h3_studio.production.post_render_quality import (
    candidate_quality_report,
)
from h3_studio.production.qc_jobs import refresh_post_render_quality_evidence
from h3_studio.production.qc_policy import (
    AutomaticDecision,
    AutopilotMode,
    QCPolicyProfile,
    decide_quality,
)
from h3_studio.production.quality_run import (
    get_or_create_quality_run,
    record_quality_decision,
    stop_quality_run,
)


@dataclass(frozen=True, slots=True)
class AutopilotConfig:
    enabled: bool = False
    mode: AutopilotMode = AutopilotMode.AUTONOMOUS_ACCEPTANCE
    policy_profile: QCPolicyProfile = QCPolicyProfile.STRICT_ACCEPTANCE
    auto_confirm_events: bool = False
    allow_warnings: bool = True
    max_consecutive_rejections: int = 3
    max_decisions: int = 20
    max_total_retries: int = 12
    poll_interval_sec: float = 3.0


@dataclass(frozen=True, slots=True)
class AutopilotDecision:
    action: str
    reason: str | None = None
    codes: tuple[str, ...] = ()
    confirmed_event_ids: tuple[str, ...] = ()
    wait_reason: str | None = None
    retry_action: RetryAction | None = None


def read_autopilot_config(episode: Episode) -> AutopilotConfig:
    raw = (episode.settings_json or {}).get("autopilot") or {}
    enabled = bool(raw.get("enabled", False))
    mode_value = str(raw.get("mode") or ("AUTONOMOUS_ACCEPTANCE" if enabled else "OFF"))
    profile_value = str(raw.get("policy_profile") or "STRICT_ACCEPTANCE")
    try:
        mode = AutopilotMode(mode_value)
    except ValueError:
        mode = AutopilotMode.OFF
    try:
        profile = QCPolicyProfile(profile_value)
    except ValueError:
        profile = QCPolicyProfile.STRICT_ACCEPTANCE
    return AutopilotConfig(
        enabled=enabled and mode is not AutopilotMode.OFF,
        mode=mode,
        policy_profile=profile,
        auto_confirm_events=bool(raw.get("auto_confirm_events", False)),
        allow_warnings=bool(raw.get("allow_warnings", True)),
        max_consecutive_rejections=max(1, int(raw.get("max_consecutive_rejections", 3))),
        max_decisions=max(1, int(raw.get("max_decisions", 20))),
        max_total_retries=max(0, int(raw.get("max_total_retries", 12))),
        poll_interval_sec=max(1.0, min(60.0, float(raw.get("poll_interval_sec", 3.0)))),
    )


def _component_statuses(candidate: Candidate) -> dict[str, dict[str, Any]]:
    report = (candidate.qc_review_json or {}).get("candidate_quality_report") or {}
    raw = report.get("components") if isinstance(report, dict) else None
    return {
        str(key): dict(value)
        for key, value in (raw or {}).items()
        if isinstance(value, dict)
    }


def _refresh_report_if_needed(session: Session, candidate: Candidate) -> None:
    """Reconcile deterministic media/frame checks before making a decision.

    This also repairs evidence written by an older worker version without
    rewriting the rendered artifact or historical Candidate fields.
    """
    refreshed = refresh_post_render_quality_evidence(candidate)
    if not refreshed:
        return
    current_report = (candidate.qc_review_json or {}).get("candidate_quality_report") or {}
    current_components = dict(current_report.get("components") or {})
    merged_components = {**current_components, **refreshed}
    if merged_components == current_components:
        return
    merged = candidate_quality_report(candidate_id=str(candidate.id), components=merged_components)
    candidate.qc_review_json = {
        **dict(candidate.qc_review_json or {}),
        "candidate_quality_report": merged,
        "autopilot_evidence_refreshed_at": datetime.now(UTC).isoformat(),
    }
    row = session.scalar(
        select(CandidateQualityReportRecord).where(
            CandidateQualityReportRecord.candidate_id == candidate.id,
            CandidateQualityReportRecord.revision == 1,
        )
    )
    report_hash = hashlib.sha256(
        json.dumps(merged, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    if row is None:
        session.add(
            CandidateQualityReportRecord(
                candidate_id=candidate.id,
                revision=1,
                overall_status=str(merged["overall_status"]),
                components_json=dict(merged["components"]),
                report_hash=report_hash,
            )
        )
    else:
        row.overall_status = str(merged["overall_status"])
        row.components_json = dict(merged["components"])
        row.report_hash = report_hash


def decide_candidate(
    candidate: Candidate,
    config: AutopilotConfig,
    *,
    prior_silent_attempts: int = 0,
    prior_failure_attempts: int = 0,
) -> AutopilotDecision:
    """Make a fail-closed decision from already persisted QC evidence.

    ``Candidate.execution_snapshot_json`` is the authority for proposed event
    IDs.  The decision can explicitly confirm them only when the episode
    opted into automated event confirmation; otherwise the candidate may be
    approved but story progress remains evidence-gated for human review.
    """
    if candidate.status is not CandidateStatus.REVIEW_PENDING:
        return AutopilotDecision("WAIT", wait_reason="candidate_not_review_pending")
    review = candidate.qc_review_json or {}
    if review.get("passed") is False:
        return AutopilotDecision("REJECT", "LLM_QUALITY_GATE_FAILED", ("LLM_QUALITY_GATE_FAILED",))
    report = review.get("candidate_quality_report")
    if not isinstance(report, dict):
        return AutopilotDecision("WAIT", wait_reason="QUALITY_REPORT_NOT_AVAILABLE")
    components = _component_statuses(candidate)
    if not components:
        return AutopilotDecision("WAIT", wait_reason="QUALITY_COMPONENTS_NOT_AVAILABLE")

    policy_decision = decide_quality(
        components=components,
        profile=config.policy_profile,
        mode=config.mode,
        overall_status=str(report.get("overall_status") or ""),
    )
    if policy_decision.decision is AutomaticDecision.RETRY_QC:
        return AutopilotDecision("WAIT", wait_reason=policy_decision.reason, codes=policy_decision.codes)
    if policy_decision.decision is AutomaticDecision.SYSTEM_BLOCKED:
        return AutopilotDecision("WAIT", wait_reason=policy_decision.reason, codes=policy_decision.codes)
    if policy_decision.decision is AutomaticDecision.HOLD_FOR_HUMAN:
        return AutopilotDecision("WAIT", wait_reason=policy_decision.reason, codes=policy_decision.codes)

    blocking_codes: list[str] = []
    warnings: list[str] = []
    for key, component in components.items():
        status = str(component.get("status", "NOT_EVALUATED"))
        code = str(component.get("code") or component.get("adapter_status") or key)
        if status == "BLOCKING":
            blocking_codes.append(code)
        elif status in {"WARNING", "NOT_EVALUATED"}:
            warnings.append(code)
    if blocking_codes:
        # A silent CONTINUE that contains recognizable speech is an observed
        # audio-boundary failure, not an ordinary creative rejection. The
        # validated 22/5 profile is the one targeted recovery that can reduce
        # previous AV-latent speech carryover. It is deliberately used once
        # per candidate and never globally applied to silent Clips.
        fallback = None
        if "UNEXPECTED_SPEECH_DETECTED" in blocking_codes:
            # F8 Section 7: bounded, deterministic silent-retry policy.
            # Attempt 1 -> new seed (REROLL, fallback=None).
            # Attempt 2 -> SPEAKER_FIX_5CTX once, only for CONTINUE clips
            # where carryover from the previous canonical latent is
            # plausible, and never repeated for the same Candidate lineage.
            from h3_studio.production.audio_policy import SilentRetryState

            retry_state = SilentRetryState(attempt=prior_silent_attempts + 1)
            already_used_fix = getattr(candidate, "retry_action", None) is RetryAction.SPEAKER_FIX_5CTX
            retry_state.used_speaker_fix = already_used_fix
            speaker_fix_eligible = int(getattr(candidate.clip, "clip_index", 1)) > 1
            if retry_state.budget_exhausted:
                return AutopilotDecision(
                    "WAIT",
                    wait_reason="SILENT_RETRY_BUDGET_EXHAUSTED",
                    codes=tuple(dict.fromkeys(blocking_codes)),
                )
            next_action = retry_state.next_retry_action(
                audio_carryover_suspected=speaker_fix_eligible,
                speaker_fix_eligible=speaker_fix_eligible and not already_used_fix,
            )
            if next_action["action"] == "SPEAKER_FIX_5CTX":
                fallback = RetryAction.SPEAKER_FIX_5CTX
        else:
            # F9 Section 12: every other BLOCKING code routes through the
            # same deterministic ProductionFailureRouter table instead of a
            # single generic REJECT with no strategy attached.
            from h3_studio.production.failure_router import (
                ACTION_BLOCK_SYSTEM,
                ACTION_HUMAN_REVIEW_REQUIRED,
                route_failure,
            )

            decision = route_failure(blocking_codes[0], prior_attempts=prior_failure_attempts)
            if decision.action in {ACTION_BLOCK_SYSTEM, ACTION_HUMAN_REVIEW_REQUIRED}:
                return AutopilotDecision(
                    "WAIT",
                    wait_reason=f"FAILURE_ROUTER_{decision.action}",
                    codes=tuple(dict.fromkeys(blocking_codes)),
                )
            fallback = decision.retry_action
        return AutopilotDecision(
            "REJECT",
            blocking_codes[0],
            tuple(dict.fromkeys(blocking_codes)),
            retry_action=fallback,
        )

    if policy_decision.decision is AutomaticDecision.AUTO_REJECT:
        return AutopilotDecision(
            "REJECT",
            policy_decision.codes[0] if policy_decision.codes else policy_decision.reason,
            policy_decision.codes,
        )
    if warnings and (not config.allow_warnings or config.policy_profile is QCPolicyProfile.STRICT_ACCEPTANCE):
        return AutopilotDecision("WAIT", wait_reason="QC_WARNINGS_NOT_ALLOWED")

    # F11: LLM proposed event IDs remain proposal-only.  Autopilot may approve
    # a candidate under a strict QC policy, but it does not mark authored story
    # events completed unless a future post-render story evaluator produces
    # actual event evidence.
    return AutopilotDecision("APPROVE", codes=tuple(warnings), confirmed_event_ids=())


def _candidate_rejection_count(session: Session, candidate: Candidate) -> int:
    return int(
        session.query(Candidate)
        .filter(
            Candidate.clip_id == candidate.clip_id,
            Candidate.status == CandidateStatus.REJECTED,
        )
        .count()
    )


def _claim_review_command(
    session: Session,
    candidate: Candidate,
    *,
    action: str,
    decision: AutopilotDecision,
) -> str | None:
    """Durably claim one automatic review so two app processes cannot race."""
    key = f"autopilot-review:{action.lower()}:{candidate.id}"
    existing = session.scalar(
        select(ProductionCommand).where(ProductionCommand.idempotency_key == key)
    )
    if existing is not None:
        if existing.status in {"COMPLETE", "PHASE_A_COMMITTED", "RUNNING", "STARTED"}:
            return None
        existing.status = "STARTED"
        existing.error_code = None
        existing.error_message = None
        existing.claimed_at = datetime.now(UTC).replace(tzinfo=None)
        session.commit()
        return key
    command = ProductionCommand(
        episode_id=candidate.clip.episode_id,
        project_id=candidate.clip.episode.project_id,
        candidate_id=candidate.id,
        command_type=action.upper(),
        idempotency_key=key,
        source="AUTOPILOT",
        payload_hash=hashlib.sha256(
            json.dumps(
                {"candidate_id": str(candidate.id), "action": action, "codes": decision.codes},
                sort_keys=True,
            ).encode()
        ).hexdigest(),
        status="STARTED",
        current_stage="REVIEW_DECISION",
        claimed_at=datetime.now(UTC).replace(tzinfo=None),
        retryable=True,
        target_snapshot_json={
            "autopilot": True,
            "decision": action,
            "codes": list(decision.codes),
        },
        scope_snapshot_json={
            "project_id": str(candidate.clip.episode.project_id),
            "episode_id": str(candidate.clip.episode_id),
            "clip_id": str(candidate.clip_id),
            "candidate_id": str(candidate.id),
            "beat_id": str(candidate.clip.beat_id) if candidate.clip.beat_id else None,
        },
    )
    session.add(command)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return None
    return key


async def process_candidate(request: Any, candidate_id: uuid.UUID) -> dict[str, Any]:
    from h3_studio.production.automated_review_service import execute_automated_review

    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            return {"status": "MISSING"}
        episode = session.get(Episode, candidate.clip.episode_id)
        if episode is None:
            return {"status": "MISSING_EPISODE"}
        config = read_autopilot_config(episode)
        _refresh_report_if_needed(session, candidate)
        run = get_or_create_quality_run(
            session,
            project_id=candidate.clip.episode.project_id,
            episode_id=candidate.clip.episode_id,
            mode=config.mode,
            policy_profile=config.policy_profile,
            max_decisions=config.max_decisions,
            max_consecutive_failures=config.max_consecutive_rejections,
        )
        if run.status != "RUNNING":
            return {
                "status": "STOPPED",
                "reason": run.stop_reason or "QUALITY_RUN_NOT_RUNNING",
                "run_id": str(run.id),
            }
        metrics = dict(run.metrics_json or {})
        retry_count = sum(
            int(metrics.get(key, 0) or 0)
            for key in ("rerolls", "rewrites", "speaker_fixes")
        )
        if retry_count >= config.max_total_retries:
            stop_quality_run(session, run, reason="MAX_TOTAL_RETRIES_REACHED")
            session.commit()
            return {"status": "PAUSED", "reason": "MAX_TOTAL_RETRIES_REACHED"}
        session.commit()
        prior_silent_attempts = int(
            session.query(Candidate)
            .filter(
                Candidate.clip_id == candidate.clip_id,
                Candidate.status == CandidateStatus.REJECTED,
                Candidate.rejection_reason.ilike("%UNEXPECTED_SPEECH_DETECTED%"),
            )
            .count()
        )
        # Generic proxy: total prior rejections on this Clip. The exact
        # failure-code the router will see isn't known until decide_candidate
        # runs, so this counts all-cause rejections rather than per-code —
        # a conservative (never under-counts a single failure class) input
        # to the bounded-retry budget.
        prior_failure_attempts = _candidate_rejection_count(session, candidate)
        decision = decide_candidate(
            candidate,
            config,
            prior_silent_attempts=prior_silent_attempts,
            prior_failure_attempts=prior_failure_attempts,
        )
        if decision.action == "WAIT":
            if decision.wait_reason in {
                "DETERMINISTIC_APPLICATION_TRUTH_FAILED",
                "RETRY_BUDGET_EXHAUSTED",
                "SILENT_RETRY_BUDGET_EXHAUSTED",
                "MAX_TOTAL_RETRIES_REACHED",
            }:
                stop_quality_run(session, run, reason=decision.wait_reason)
            record_quality_decision(
                session,
                run=run,
                candidate=candidate,
                decision="HOLD_FOR_HUMAN",
                overall_status=str(
                    ((candidate.qc_review_json or {}).get("candidate_quality_report") or {}).get(
                        "overall_status", "NOT_EVALUATED"
                    )
                ),
                reason_codes=decision.codes or (decision.wait_reason or "WAIT",),
                result={"wait_reason": decision.wait_reason},
            )
            session.commit()
            return {"status": "WAIT", "reason": decision.wait_reason}
        if decision.action == "REJECT" and _candidate_rejection_count(session, candidate) >= config.max_consecutive_rejections:
            settings = dict(episode.settings_json or {})
            auto = dict(settings.get("autopilot") or {})
            auto.update({"paused": True, "pause_reason": "AUTOPILOT_REJECTION_LIMIT"})
            settings["autopilot"] = auto
            episode.settings_json = settings
            stop_quality_run(session, run, reason="AUTOPILOT_REJECTION_LIMIT")
            session.commit()
            return {"status": "PAUSED", "reason": "AUTOPILOT_REJECTION_LIMIT"}
        key = _claim_review_command(
            session, candidate, action=decision.action.lower(), decision=decision
        )
        if key is None:
            return {"status": "ALREADY_CLAIMED"}
        episode_id = candidate.clip.episode_id
        component_statuses = _component_statuses(candidate)
    result = await execute_automated_review(
        request,
        candidate_id=candidate_id,
        action=decision.action.lower(),
        decision=decision,
        component_statuses=component_statuses,
        idempotency_key=key,
        retry_action=decision.retry_action,
    )
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is not None:
            episode = session.get(Episode, candidate.clip.episode_id)
            if episode is not None:
                config = read_autopilot_config(episode)
                run = get_or_create_quality_run(
                    session,
                    project_id=candidate.clip.episode.project_id,
                    episode_id=candidate.clip.episode_id,
                    mode=config.mode,
                    policy_profile=config.policy_profile,
                    max_decisions=config.max_decisions,
                    max_consecutive_failures=config.max_consecutive_rejections,
                )
                review_command = session.scalar(
                    select(ProductionCommand).where(ProductionCommand.idempotency_key == key)
                )
                record_quality_decision(
                    session,
                    run=run,
                    candidate=candidate,
                    decision=f"AUTO_{decision.action}",
                    overall_status=str(
                        ((candidate.qc_review_json or {}).get("candidate_quality_report") or {}).get(
                            "overall_status", "NOT_EVALUATED"
                        )
                    ),
                    reason_codes=decision.codes or (decision.reason or decision.action,),
                    retry_action=decision.retry_action.value if decision.retry_action else None,
                    review_command_id=review_command.id if review_command is not None else None,
                    result=result,
                )
                session.commit()
    return {"status": decision.action, "episode_id": str(episode_id), **result}


async def run_autopilot_loop(request: Any, stop_event: asyncio.Event) -> None:
    """Continuously review eligible Candidates for explicitly enabled Episodes."""
    factory: sessionmaker[Session] = request.app.state.session_factory
    while not stop_event.is_set():
        candidate_id: uuid.UUID | None = None
        interval = 3.0
        try:
            with factory() as session:
                candidates = list(
                    session.scalars(
                        select(Candidate)
                        .join(Clip, Clip.id == Candidate.clip_id)
                        .join(Episode, Episode.id == Clip.episode_id)
                        .where(Candidate.status == CandidateStatus.REVIEW_PENDING)
                        .order_by(Candidate.created_at)
                    )
                )
                for candidate in candidates:
                    episode = session.get(Episode, candidate.clip.episode_id)
                    if episode is None:
                        continue
                    config = read_autopilot_config(episode)
                    interval = min(interval, config.poll_interval_sec)
                    if config.enabled and not bool((episode.settings_json or {}).get("autopilot", {}).get("paused")):
                        qc_running = session.scalar(
                            select(QCJob.id).where(
                                QCJob.candidate_id == candidate.id,
                                QCJob.status.in_(("QUEUED", "RUNNING")),
                            )
                        )
                        if qc_running is None:
                            candidate_id = candidate.id
                            break
            if candidate_id is not None:
                await process_candidate(request, candidate_id)
        except OperationalError:
            # A transient SQLite lock must not stop the process-wide worker.
            pass
        except Exception:
            # The durable review claim/error state is the recovery authority;
            # the loop remains alive for another candidate/tick.
            request.app.state.last_autopilot_error = "automatic review tick failed"
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=max(1.0, interval))
        except TimeoutError:
            continue


__all__ = [
    "AutopilotConfig",
    "AutopilotDecision",
    "decide_candidate",
    "process_candidate",
    "read_autopilot_config",
    "run_autopilot_loop",
]
