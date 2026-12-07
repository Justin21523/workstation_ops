from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, NotificationActionAudit, NotificationEvent
from h3_studio.domain.enums import RetryAction
from h3_studio.notification_channels import verify_action_token
from h3_studio.notifications import (
    acknowledge_notification,
    list_notifications,
    update_candidate_review_lifecycle,
)
from h3_studio.production.candidate_eligibility import evaluate_candidate_action_eligibility
from h3_studio.production.memory_delta_approval import (
    MemoryDeltaApprovalError,
    proposed_memory_deltas_for_candidate,
    resolve_selected_memory_proposals,
)
from h3_studio.production.rejection_contract import build_rejection_reason

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: uuid.UUID
    event_key: str
    event_type: str
    severity: str
    title: str
    body: str
    target: dict[str, object]
    channels: list[object]
    delivery: dict[str, object]
    acknowledged_at: datetime | None
    created_at: datetime


class NotificationActionRequest(BaseModel):
    action: str
    source: str = Field(default="API", max_length=32)
    actor_id: str | None = Field(default=None, max_length=160)
    checklist: dict[str, bool] = Field(default_factory=dict)
    actual_ending_state: dict[str, object] | None = None
    ending_confirmation: str | None = Field(default=None, max_length=24)
    confirmed_event_ids: tuple[str, ...] = ()
    exit_condition_met: bool = False
    actual_first_speaker: str | None = Field(default=None, max_length=160)
    actual_last_speaker: str | None = Field(default=None, max_length=160)
    review_notes: str | None = None
    reason: str | None = None
    reasons: tuple[str, ...] = ()
    interaction_id: str | None = Field(default=None, max_length=128)
    confirmed_memory_proposal_ids: tuple[str, ...] = ()
    confirmed_memory_deltas: tuple[object, ...] = ()
    execute_phase_b: bool = True
    ack_attempted_at: datetime | None = None
    ack_completed_at: datetime | None = None
    ack_http_status: int | None = None
    ack_latency_ms: float | None = None


class NotificationAuditResponse(BaseModel):
    id: uuid.UUID
    action: str
    source: str
    actor_id: str | None
    outcome: str
    detail: dict[str, object]
    created_at: datetime


def _response(event: NotificationEvent) -> NotificationResponse:
    return NotificationResponse(
        id=event.id,
        event_key=event.event_key,
        event_type=event.event_type,
        severity=event.severity,
        title=event.title,
        body=event.body,
        target=dict(event.target_json or {}),
        channels=list(event.channels_json or []),
        delivery=dict(event.delivery_json or {}),
        acknowledged_at=event.acknowledged_at,
        created_at=event.created_at,
    )


def _audit(
    session: Session,
    notification_id: uuid.UUID,
    *,
    action: str,
    source: str,
    actor_id: str | None,
    outcome: str,
    detail: dict[str, object] | None = None,
) -> None:
    session.add(
        NotificationActionAudit(
            notification_id=notification_id,
            action=action,
            source=source,
            actor_id=actor_id,
            outcome=outcome,
            detail_json=detail or {},
        )
    )


@router.get("", response_model=list[NotificationResponse])
def get_notifications(request: Request, unread_only: bool = False) -> list[NotificationResponse]:
    with request.app.state.session_factory() as session:
        return [_response(item) for item in list_notifications(session, unread_only=unread_only)]


@router.get("/unread-count")
def unread_count(request: Request) -> dict[str, int]:
    with request.app.state.session_factory() as session:
        return {"count": len(list_notifications(session, unread_only=True))}


@router.get("/{notification_id}/audit", response_model=list[NotificationAuditResponse])
def notification_audit(
    notification_id: uuid.UUID, request: Request
) -> list[NotificationAuditResponse]:
    with request.app.state.session_factory() as session:
        if session.get(NotificationEvent, notification_id) is None:
            raise HTTPException(status_code=404, detail="notification does not exist")
        audits = (
            session.query(NotificationActionAudit)
            .filter_by(notification_id=notification_id)
            .order_by(NotificationActionAudit.created_at)
            .all()
        )
        return [
            NotificationAuditResponse(
                id=item.id,
                action=item.action,
                source=item.source,
                actor_id=item.actor_id,
                outcome=item.outcome,
                detail=dict(item.detail_json or {}),
                created_at=item.created_at,
            )
            for item in audits
        ]


@router.post("/{notification_id}/ack", response_model=NotificationResponse)
def ack_notification(notification_id: uuid.UUID, request: Request) -> NotificationResponse:
    with request.app.state.session_factory() as session:
        item = acknowledge_notification(session, notification_id)
        if item is None:
            raise HTTPException(status_code=404, detail="notification does not exist")
        _audit(
            session,
            item.id,
            action="ack",
            source="DESKTOP",
            actor_id=None,
            outcome="acknowledged",
        )
        session.commit()
        return _response(item)


@router.post("/actions/{token}")
async def execute_channel_action(
    token: str, payload: NotificationActionRequest, request: Request
) -> dict[str, object]:
    try:
        signed = verify_action_token(request.app.state.settings.notification_action_secret, token)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if signed.get("action") not in (payload.action, "review"):
        raise HTTPException(status_code=403, detail="action does not match token")
    target = signed.get("target")
    candidate_id = (
        uuid.UUID(str(target.get("candidate_id")))
        if isinstance(target, dict) and target.get("candidate_id")
        else None
    )
    with request.app.state.session_factory() as session:
        notification = session.get(NotificationEvent, uuid.UUID(str(signed["notification_id"])))
        if notification is None:
            raise HTTPException(status_code=404, detail="notification does not exist")
        if (
            payload.action in {"approve", "reject", "reroll", "rewrite", "speaker_fix"}
            and notification.event_type != "REVIEW_PENDING"
        ):
            raise HTTPException(
                status_code=409, detail=f"{payload.action} action requires a REVIEW_PENDING event"
            )
        if not isinstance(target, dict):
            target = dict(notification.target_json or {})
        stored_target = dict(notification.target_json or {})
        for key in ("project_id", "episode_id", "clip_id", "candidate_id", "state_revision"):
            if key in stored_target and str(target.get(key)) != str(stored_target[key]):
                raise HTTPException(status_code=409, detail="signed notification scope mismatch")
        candidate_id = (
            uuid.UUID(str(target.get("candidate_id"))) if target.get("candidate_id") else None
        )
        if payload.action == "ack":
            acknowledge_notification(session, notification.id)
            _audit(
                session,
                notification.id,
                action="ack",
                source=payload.source,
                actor_id=payload.actor_id,
                outcome="acknowledged",
            )
            session.commit()
            return {"status": "acknowledged"}
        if candidate_id is None:
            raise HTTPException(status_code=409, detail="notification has no candidate target")
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        clip = candidate.clip
        episode = clip.episode
        if notification.candidate_id is not None and notification.candidate_id != candidate.id:
            raise HTTPException(status_code=409, detail="notification candidate scope mismatch")
        if notification.clip_id is not None and notification.clip_id != clip.id:
            raise HTTPException(status_code=409, detail="notification clip scope mismatch")
        if notification.episode_id is not None and notification.episode_id != episode.id:
            raise HTTPException(status_code=409, detail="notification episode scope mismatch")
        if notification.project_id is not None and notification.project_id != episode.project_id:
            raise HTTPException(status_code=409, detail="notification project scope mismatch")

        eligibility = evaluate_candidate_action_eligibility(candidate)
        backend_started_at = datetime.now()

        from h3_studio.production.candidate_approval import CandidateApprovalError
        from h3_studio.production.candidate_review import CandidateReviewError
        from h3_studio.production.review_command_service import (
            ReviewCommandError,
            execute_review_command,
        )
        from h3_studio.production.review_evidence import ReviewEvidence

        command_result: dict[str, object]

        if payload.action == "approve":
            # Idempotent return if already canonical approved
            if candidate.status.value == "APPROVED" and clip.canonical_candidate_id == candidate.id:
                return {
                    "status": "approved",
                    "candidate_id": str(candidate.id),
                    "candidate_status": "APPROVED",
                    "clip_status": "ACCEPTED",
                    "canonical_candidate_id": str(clip.canonical_candidate_id),
                }
            if not eligibility.approve.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=f"approve ineligible: {'; '.join(eligibility.approve.reasons)}",
                )
            proposals = proposed_memory_deltas_for_candidate(candidate)
            if (
                proposals
                and not payload.confirmed_memory_proposal_ids
                and not payload.confirmed_memory_deltas
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Approval requires explicit memory proposal selection in Studio or explicit proposal IDs",
                )
            selected_memory_deltas: tuple[object, ...] = ()
            if payload.confirmed_memory_proposal_ids:
                try:
                    selected_memory_deltas = resolve_selected_memory_proposals(
                        candidate, payload.confirmed_memory_proposal_ids
                    )
                except MemoryDeltaApprovalError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            elif payload.confirmed_memory_deltas:
                selected_memory_deltas = payload.confirmed_memory_deltas

            ending_confirmation = payload.ending_confirmation
            actual_ending_state = payload.actual_ending_state

            if ending_confirmation is None:
                if actual_ending_state is not None:
                    ending_confirmation = "EDITED_ACTUAL"
                elif payload.checklist.get("ending_matches_planned") is True:
                    ending_confirmation = "MATCHES_PLANNED"
                elif (
                    clip.actual_ending_state_json
                    and isinstance(clip.actual_ending_state_json, dict)
                    and bool(clip.actual_ending_state_json)
                ):
                    # Persisted Actual Ending evidence is complete; Discord Approve acts
                    # as explicit human confirmation of that rendered ending.
                    ending_confirmation = "EDITED_ACTUAL"
                    actual_ending_state = dict(clip.actual_ending_state_json)
                else:
                    raise HTTPException(
                        status_code=409,
                        detail="Complete Actual Ending verification in Studio before remote approval.",
                    )
            elif ending_confirmation == "EDITED_ACTUAL" and not actual_ending_state:
                if (
                    clip.actual_ending_state_json
                    and isinstance(clip.actual_ending_state_json, dict)
                    and bool(clip.actual_ending_state_json)
                ):
                    actual_ending_state = dict(clip.actual_ending_state_json)
                else:
                    raise HTTPException(
                        status_code=422,
                        detail="EDITED_ACTUAL requires actual_ending_state",
                    )

            evidence = ReviewEvidence(
                candidate_id=str(candidate.id),
                qc_results=dict(payload.checklist),
                confirmed_event_ids=payload.confirmed_event_ids,
                ending_confirmation=ending_confirmation,
                actual_ending_state=(
                    dict(actual_ending_state)
                    if ending_confirmation == "EDITED_ACTUAL" and actual_ending_state
                    else None
                ),
                actual_first_speaker=payload.actual_first_speaker,
                actual_last_speaker=payload.actual_last_speaker,
                exit_condition_met=payload.exit_condition_met,
                notes=payload.review_notes or payload.reason,
                confirmed_memory_deltas=selected_memory_deltas,
            )

            try:
                command_result = await execute_review_command(
                    request,
                    candidate_id,
                    action="approve",
                    actual_ending_state=actual_ending_state,
                    checklist=payload.checklist,
                    review_evidence=evidence,
                    idempotency_key=f"review:approve:{candidate.id}",
                    source=payload.source,
                    execute_phase_b=payload.execute_phase_b,
                )
            except (ReviewCommandError, CandidateApprovalError, CandidateReviewError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        elif payload.action == "reroll":
            if not eligibility.reroll.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=f"reroll ineligible: {'; '.join(eligibility.reroll.reasons)}",
                )
            try:
                command_result = await execute_review_command(
                    request,
                    candidate_id,
                    action="reject",
                    retry_action=RetryAction.REROLL,
                    reason=payload.reason or "Reroll requested via remote review",
                    notes=payload.review_notes,
                    idempotency_key=f"review:reroll:{candidate.id}",
                    source=payload.source,
                    execute_phase_b=payload.execute_phase_b,
                )
            except (ReviewCommandError, CandidateReviewError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        elif payload.action == "rewrite":
            if not eligibility.rewrite.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=f"rewrite ineligible: {'; '.join(eligibility.rewrite.reasons)}",
                )
            reason = (
                build_rejection_reason(payload.reasons, free_text=payload.reason)
                or payload.reason
            )
            if not reason or not reason.strip():
                raise HTTPException(status_code=422, detail="rewrite requires a revision reason")
            try:
                command_result = await execute_review_command(
                    request,
                    candidate_id,
                    action="reject",
                    retry_action=RetryAction.REWRITE,
                    reason=reason,
                    notes=payload.review_notes,
                    idempotency_key=f"review:rewrite:{candidate.id}",
                    source=payload.source,
                    execute_phase_b=payload.execute_phase_b,
                )
            except (ReviewCommandError, CandidateReviewError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        elif payload.action == "speaker_fix":
            if not eligibility.speaker_fix.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=f"speaker_fix ineligible: {'; '.join(eligibility.speaker_fix.reasons)}",
                )
            try:
                command_result = await execute_review_command(
                    request,
                    candidate_id,
                    action="reject",
                    retry_action=RetryAction.SPEAKER_FIX_5CTX,
                    reason=payload.reason or "SPEAKER_CARRYOVER",
                    notes=payload.review_notes,
                    idempotency_key=f"review:speaker_fix:{candidate.id}",
                    source=payload.source,
                    execute_phase_b=payload.execute_phase_b,
                )
            except (ReviewCommandError, CandidateReviewError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        elif payload.action in {"retry", "infrastructure_retry"}:
            if not eligibility.infrastructure_retry.eligible:
                raise HTTPException(
                    status_code=409,
                    detail=f"infrastructure_retry ineligible: {'; '.join(eligibility.infrastructure_retry.reasons)}",
                )
            from h3_studio.api.routes.review_retry import infrastructure_retry_candidate

            retry_response = await infrastructure_retry_candidate(candidate_id, request)
            command_result = dict(retry_response.model_dump(mode="json"))
            update_candidate_review_lifecycle(
                session,
                candidate,
                status_text="RETRYING EXECUTION",
                source=payload.source,
                body=f"Clip {clip.clip_index}, Candidate {candidate.candidate_number} infrastructure retry initiated.",
                event_id=notification.id,
            )

        elif payload.action == "reject":
            if clip.canonical_candidate_id is not None:
                raise HTTPException(
                    status_code=409, detail="Clip already has an approved canonical candidate"
                )
            from h3_studio.domain.enums import CandidateStatus

            if candidate.status is not CandidateStatus.REVIEW_PENDING:
                raise HTTPException(
                    status_code=409,
                    detail=f"Candidate status is {candidate.status.value}; only REVIEW_PENDING can be rejected.",
                )
            reason = (
                build_rejection_reason(payload.reasons, free_text=payload.reason)
                or payload.reason
                or "OTHER"
            )
            try:
                command_result = await execute_review_command(
                    request,
                    candidate_id,
                    action="reject",
                    reason=reason,
                    notes=payload.review_notes,
                    idempotency_key=f"review:reject:{candidate.id}",
                    source=payload.source,
                    execute_phase_b=payload.execute_phase_b,
                )
            except (ReviewCommandError, CandidateReviewError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        else:
            raise HTTPException(status_code=422, detail="unsupported notification action")

        status_text = (
            "APPROVED"
            if payload.action == "approve"
            else "REJECTED"
            if payload.action == "reject"
            else payload.action.upper()
        )
        update_candidate_review_lifecycle(
            session,
            candidate,
            status_text=status_text,
            source=payload.source,
            body=(
                f"Clip {clip.clip_index}, Candidate {candidate.candidate_number} "
                f"{status_text} via {payload.source}."
            ),
            event_id=notification.id,
        )
        acknowledge_notification(session, notification.id)
        _audit(
            session,
            notification.id,
            action=payload.action,
            source=payload.source,
            actor_id=payload.actor_id,
            outcome=str(command_result.get("status", "completed")),
            detail={
                **command_result,
                "interaction_id": payload.interaction_id,
                "ack_attempted_at": (
                    payload.ack_attempted_at.isoformat() if payload.ack_attempted_at else None
                ),
                "ack_completed_at": (
                    payload.ack_completed_at.isoformat() if payload.ack_completed_at else None
                ),
                "ack_http_status": payload.ack_http_status,
                "ack_latency_ms": payload.ack_latency_ms,
                "backend_command_started_at": backend_started_at.isoformat(),
            },
        )
        session.commit()
        return command_result
