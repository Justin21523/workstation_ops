from __future__ import annotations

import uuid
from typing import Annotated, Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.api.dependencies import (
    LLMProviderFactory,
    get_llm_provider_factory,
    open_llm_provider,
)
from h3_studio.api.routes.planning import (
    AutoPrepareNextRequest,
    CandidatePreparationResponse,
    auto_prepare_next_candidate,
)
from h3_studio.api.routes.review_retry import CandidateRerollActionResponse, _workflow_injector
from h3_studio.db.models import (
    Beat,
    Candidate,
    Clip,
    NotificationEvent,
    ReferencePreset,
    StoryLedgerEntry,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    RetryAction,
    StoryActorType,
    StoryEventType,
)
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.notifications import acknowledge_notification, enqueue_notification
from h3_studio.planning.candidate_adapter import build_candidate_generation_request
from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31, uses_v31
from h3_studio.planning.h3_prompt_v3.budget import compiler_owns_timing
from h3_studio.planning.service import PlanningService
from h3_studio.production.candidate_approval import (
    CandidateApprovalError,
)
from h3_studio.production.candidate_review import (
    CandidateReviewError,
    reject_candidate,
    select_candidate_for_review,
)
from h3_studio.production.memory_delta_approval import (
    MemoryDeltaApprovalError,
    proposed_memory_deltas_for_candidate,
    resolve_selected_memory_proposals,
)
from h3_studio.production.rejection_contract import build_rejection_reason
from h3_studio.production.review_evidence import ReviewEvidence
from h3_studio.story.events import append_story_event
from h3_studio.story.schemas import ConfirmedMemoryDeltaInput, StoryEventPayload
from h3_studio.workflows.injector import ReferenceInjection

router = APIRouter(
    prefix="/review/candidates",
    tags=["review"],
)


class CandidateApproveRequest(BaseModel):
    # The normal one-click path confirms the validated planned ending. Raw
    # JSON is only an advanced amendment, not an approval prerequisite.
    actual_ending_state: dict[str, Any] | None = None
    actual_first_speaker: str | None = None
    actual_last_speaker: str | None = None
    checklist: dict[str, bool] = Field(default_factory=dict)
    ending_confirmation: str | None = None
    confirmed_event_ids: tuple[str, ...] = ()
    exit_condition_met: bool = False
    review_notes: str | None = None
    # LF2-R4T-F14-B3-2: strictly typed end to end (ConfirmedMemoryDeltaInput
    # discriminated union, never list[dict[str, Any]]) -- optional, empty by
    # default. A Clip that establishes no durable semantic state (a silent
    # reaction, a camera-only transition, ...) approves exactly as before.
    confirmed_memory_deltas: tuple[ConfirmedMemoryDeltaInput, ...] = ()
    confirmed_memory_proposal_ids: tuple[str, ...] = ()

    @field_validator("actual_ending_state")
    @classmethod
    def validate_actual_ending_state(
        cls,
        value: dict[str, Any],
    ) -> dict[str, Any]:
        if not value:
            raise ValueError("actual_ending_state must not be empty")

        return value


class ApprovalDraftResponse(BaseModel):
    candidate_id: uuid.UUID
    checklist: dict[str, bool]
    proposed_actual_ending_state: dict[str, Any]
    proposed_first_speaker: str | None
    proposed_last_speaker: str | None
    render_metadata: dict[str, Any]
    qc_summary: dict[str, Any]
    references_summary: list[dict[str, Any]]
    proposed_memory_deltas: tuple[dict[str, Any], ...] = ()


class CandidateRejectRequest(BaseModel):
    reason: str | None = None
    reasons: tuple[str, ...] = ()
    review_notes: str | None = None

    @model_validator(mode="after")
    def require_reason(self) -> CandidateRejectRequest:
        if not build_rejection_reason(self.reasons, free_text=self.reason):
            raise ValueError("at least one rejection reason is required")
        return self

    @field_validator("reason")
    @classmethod
    def normalize_reason(
        cls,
        value: str | None,
    ) -> str | None:
        return value.strip() if value is not None else None


class EndingEvidenceAmendmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    actual_ending_state: dict[str, Any]
    actual_first_speaker: str | None = None
    actual_last_speaker: str | None = None
    reason: str = Field(min_length=1, max_length=2000)
    idempotency_key: str = Field(min_length=1, max_length=240)


class CandidateReviewActionResponse(BaseModel):
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    candidate_status: CandidateStatus
    clip_status: ClipStatus
    canonical_candidate_id: uuid.UUID | None
    canonical_video_path: str | None
    canonical_latent_path: str | None
    rejection_reason: str | None
    review_notes: str | None
    actual_ending_state: dict[str, Any]
    actual_first_speaker: str | None
    actual_last_speaker: str | None
    auto_next_run_id: uuid.UUID | None = None
    auto_next_status: str | None = None
    auto_candidate_id: uuid.UUID | None = None


class ApproveAndPrepareNextRequest(CandidateApproveRequest):
    model_config = ConfigDict(extra="forbid", frozen=True)

    creative_direction: str = Field(default="", max_length=4000)
    workflow_profile_id: uuid.UUID | None = None
    seed: int = Field(ge=0, le=2**63 - 1)
    output_prefix: str = Field(min_length=1)
    latent_prefix: str = Field(min_length=1)
    references: tuple[ReferenceInjection, ...] = ()
    reference_preset_id: uuid.UUID | None = None
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)


class ApproveAndPrepareNextResponse(BaseModel):
    approval: CandidateReviewActionResponse
    preparation: CandidatePreparationResponse


def _session_factory(
    request: Request,
) -> sessionmaker[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory

    return factory


def _resolve_review_memory_deltas(
    session: Session,
    candidate: Candidate,
    payload: CandidateApproveRequest,
) -> tuple[ConfirmedMemoryDeltaInput, ...]:
    if payload.confirmed_memory_proposal_ids and payload.confirmed_memory_deltas:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="MEMORY_PROPOSAL_SELECTION_CONFLICT",
        )
    if not payload.confirmed_memory_proposal_ids:
        return payload.confirmed_memory_deltas
    try:
        return resolve_selected_memory_proposals(candidate, payload.confirmed_memory_proposal_ids)
    except MemoryDeltaApprovalError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def _action_response(
    candidate: Candidate,
) -> CandidateReviewActionResponse:
    clip = candidate.clip

    return CandidateReviewActionResponse(
        candidate_id=candidate.id,
        clip_id=clip.id,
        candidate_status=candidate.status,
        clip_status=clip.status,
        canonical_candidate_id=(clip.canonical_candidate_id),
        canonical_video_path=(candidate.canonical_video_path),
        canonical_latent_path=(candidate.canonical_latent_path),
        rejection_reason=candidate.rejection_reason,
        review_notes=candidate.review_notes,
        actual_ending_state=dict(clip.actual_ending_state_json or {}),
        actual_first_speaker=clip.actual_first_speaker,
        actual_last_speaker=clip.actual_last_speaker,
    )


@router.post("/{candidate_id}/amend-ending-evidence", response_model=CandidateReviewActionResponse)
def amend_ending_evidence(
    candidate_id: uuid.UUID,
    payload: EndingEvidenceAmendmentRequest,
    request: Request,
) -> CandidateReviewActionResponse:
    """Amend only approved continuation evidence; generation history is immutable."""
    with _session_factory(request)() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        clip = candidate.clip
        if (
            candidate.status is not CandidateStatus.APPROVED
            or clip.canonical_candidate_id != candidate.id
        ):
            raise HTTPException(
                status_code=409,
                detail="only the approved canonical Candidate can be amended",
            )
        if not payload.actual_ending_state:
            raise HTTPException(status_code=422, detail="actual ending evidence must not be empty")
        before = dict(clip.actual_ending_state_json or {})
        clip.actual_ending_state_json = dict(payload.actual_ending_state)
        clip.actual_first_speaker = payload.actual_first_speaker
        clip.actual_last_speaker = payload.actual_last_speaker
        ledger = session.scalar(select(StoryLedgerEntry).where(StoryLedgerEntry.clip_id == clip.id))
        if ledger is not None:
            ledger.actual_ending_state_json = dict(payload.actual_ending_state)
            ledger.first_speaker = payload.actual_first_speaker
            ledger.last_speaker = payload.actual_last_speaker
        append_story_event(
            session,
            clip.episode_id,
            StoryEventPayload(
                event_type=StoryEventType.MANUAL_OVERRIDE,
                aggregate_type="CANONICAL_ENDING_EVIDENCE",
                aggregate_id=str(clip.id),
                actor_type=StoryActorType.HUMAN,
                idempotency_key=payload.idempotency_key,
                payload={
                    "operation": "CANONICAL_ENDING_AMENDED",
                    "reason": payload.reason,
                    "before": before,
                    "after": dict(payload.actual_ending_state),
                },
            ),
        )
        session.commit()
        session.refresh(candidate)
        return _action_response(candidate)


def _raise_review_http_error(
    exc: CandidateApprovalError | CandidateReviewError | Exception,
) -> NoReturn:
    detail = str(exc)

    if detail == "candidate does not exist":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=detail,
        ) from exc

    if detail.startswith("canonical artifact promotion failed"):
        raise HTTPException(
            status_code=(status.HTTP_500_INTERNAL_SERVER_ERROR),
            detail="canonical artifact promotion failed",
        ) from exc

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=detail,
    ) from exc


@router.post(
    "/{candidate_id}/approve",
    response_model=CandidateReviewActionResponse,
    summary="[PHASE_A_ONLY_ADMIN_OPERATION] Approve without production advance",
)
async def approve_review_candidate(
    candidate_id: uuid.UUID,
    payload: CandidateApproveRequest,
    request: Request,
) -> CandidateReviewActionResponse:
    """PHASE_A_ONLY_ADMIN_OPERATION.

    F9 Section 4: this route commits canonical Phase A state and creates the
    durable Phase B ``ProductionCommand`` in ``PENDING`` status, but does
    NOT execute Phase B inline (``execute_phase_b=False``) — it relies on
    the background ``run_production_command_loop`` poller to pick the
    PENDING command up later. It exists solely as the internal building
    block for ``approve-and-prepare-next-candidate`` (which explicitly
    issues its own follow-up preparation call) and for administrative use.
    Normal Desktop production MUST use ``/approve-and-continue``; normal
    Discord/Autopilot flows call ``execute_review_command`` directly with
    ``execute_phase_b=True`` for immediate execution. Do not wire this
    route into any new normal production UI path — a normal user expects
    immediate progress, not a deferred poll cycle.
    """
    factory = _session_factory(request)

    if not payload.checklist or not all(payload.checklist.values()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="all review checklist items are required",
        )
    ending_confirmation = payload.ending_confirmation
    if ending_confirmation is None and payload.actual_ending_state is not None:
        ending_confirmation = "EDITED_ACTUAL"
    if ending_confirmation is None and payload.checklist.get("ending_matches_planned") is True:
        ending_confirmation = "MATCHES_PLANNED"
    if ending_confirmation not in {"MATCHES_PLANNED", "EDITED_ACTUAL"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="explicit ending confirmation is required before approval",
        )
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        selected_memory_deltas = _resolve_review_memory_deltas(session, candidate, payload)
    evidence = ReviewEvidence(
        candidate_id=str(candidate_id),
        confirmed_event_ids=payload.confirmed_event_ids,
        ending_confirmation=ending_confirmation,
        actual_ending_state=(
            dict(payload.actual_ending_state)
            if ending_confirmation == "EDITED_ACTUAL" and payload.actual_ending_state
            else None
        ),
        actual_first_speaker=payload.actual_first_speaker,
        actual_last_speaker=payload.actual_last_speaker,
        exit_condition_met=payload.exit_condition_met,
        notes=payload.review_notes,
        confirmed_memory_deltas=selected_memory_deltas,
    )

    from h3_studio.production.review_command_service import (
        ReviewCommandError,
        execute_review_command,
    )

    try:
        await execute_review_command(
            request,
            candidate_id,
            action="approve",
            actual_ending_state=payload.actual_ending_state,
            checklist=dict(payload.checklist),
            review_evidence=evidence,
            idempotency_key=f"review:approve:{candidate_id}",
            source="LEGACY_API",
            execute_phase_b=False,
        )
    except (ReviewCommandError, CandidateApprovalError) as exc:
        _raise_review_http_error(exc)

    with factory() as session:
        for notification in session.query(NotificationEvent).all():
            target = dict(notification.target_json or {})
            if str(target.get("candidate_id")) == str(candidate_id):
                acknowledge_notification(session, notification.id)
        session.commit()

    runtime_service = getattr(request.app.state, "runtime_service", None)
    if runtime_service is not None:
        policy = runtime_service.get_runtime_policy()
        if policy.get("reload_llm_after_render", False):
            import asyncio

            asyncio.create_task(runtime_service.switch(RuntimeMode.LLM))  # noqa: RUF006

    with factory() as session:
        cand = session.get(Candidate, candidate_id)
        if cand is None:
            raise HTTPException(status_code=404, detail="candidate not found")
        return _action_response(cand)


@router.get(
    "/{candidate_id}/approval-draft",
    response_model=ApprovalDraftResponse,
)
def get_candidate_approval_draft(
    candidate_id: uuid.UUID,
    request: Request,
) -> ApprovalDraftResponse:
    factory = _session_factory(request)
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="candidate does not exist",
            )
        clip = candidate.clip

        checklist = {
            "character_identity_acceptable": False,
            "voice_identity_acceptable": False,
            "speaker_mouth_behavior_acceptable": False,
            "quality_no_critical_failure": False,
            "ending_state_usable": False,
        }

        expected = clip.expected_ending_state_json or {}
        description = expected.get("description") or ""

        proposed_ending = {
            "location": "Planned expectation — verify against rendered video",
            "character_states": {
                "S1": {
                    "position": "Planned expectation — verify against rendered video",
                    "pose": "Planned expectation — verify against rendered video",
                    "facing": "",
                    "expression": "",
                    "mouth_state": "",
                    "gaze": "",
                }
            },
            "camera": {
                "shot": "Planned expectation — verify against rendered video",
                "movement": "",
                "final_framing": "",
            },
            "continuity_notes": f"Planned intention: {description}",
            "story_state": "",
        }

        output_meta = candidate.output_metadata_json or {}
        video_art = output_meta.get("video_artifact", {})
        art_meta = video_art.get("metadata", {}) if isinstance(video_art, dict) else {}

        render_metadata = {
            "width": art_meta.get("width") or 736,
            "height": art_meta.get("height") or 416,
            "fps": art_meta.get("fps") or 24,
            "duration_sec": art_meta.get("duration_sec") or 5.166667,
        }

        qc_review = candidate.qc_review_json or {}
        qc_summary = {
            "failures": len(qc_review.get("failures", [])),
            "warnings": len(qc_review.get("warnings", [])),
        }

        snapshot = candidate.workflow_snapshot_json or {}
        metadata = snapshot.get("metadata", {})
        refs = metadata.get("reference_snapshot", []) if isinstance(metadata, dict) else []

        refs_summary = []
        for r in refs:
            if isinstance(r, dict):
                refs_summary.append(
                    {
                        "slot_kind": r.get("slot_kind") or "PICTURE",
                        "slot_index": r.get("slot_index") or 1,
                        "checksum": r.get("input_path") or r.get("checksum") or "?",
                        "character_label": r.get("character_label") or "?",
                    }
                )

        return ApprovalDraftResponse(
            candidate_id=candidate.id,
            checklist=checklist,
            proposed_actual_ending_state=proposed_ending,
            proposed_first_speaker=clip.expected_first_speaker,
            proposed_last_speaker=clip.expected_last_speaker,
            render_metadata=render_metadata,
            qc_summary=qc_summary,
            references_summary=refs_summary,
            proposed_memory_deltas=proposed_memory_deltas_for_candidate(candidate),
        )


@router.post(
    "/{candidate_id}/approve-and-prepare-next",
    response_model=ApproveAndPrepareNextResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def approve_and_prepare_next_candidate(
    candidate_id: uuid.UUID,
    payload: ApproveAndPrepareNextRequest,
    request: Request,
) -> ApproveAndPrepareNextResponse:
    """Approve canonical output, then prepare the next Clip as QUEUED.

    Approval remains authoritative and transactional. Preparation is a
    separate follow-up operation; it never submits to ComfyUI or approves the
    newly created Candidate.
    """

    approval = await approve_review_candidate(
        candidate_id,
        CandidateApproveRequest(
                actual_ending_state=payload.actual_ending_state,
                actual_first_speaker=payload.actual_first_speaker,
                actual_last_speaker=payload.actual_last_speaker,
                checklist=payload.checklist,
                ending_confirmation=payload.ending_confirmation,
                confirmed_event_ids=payload.confirmed_event_ids,
                exit_condition_met=payload.exit_condition_met,
                review_notes=payload.review_notes,
                confirmed_memory_deltas=payload.confirmed_memory_deltas,
                confirmed_memory_proposal_ids=payload.confirmed_memory_proposal_ids,
            ),
        request,
    )
    with _session_factory(request)() as session:
        clip = session.get(Clip, approval.clip_id)
        if clip is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="approved clip no longer exists",
            )
        episode_id = clip.episode_id
    try:
        preparation = await auto_prepare_next_candidate(
            episode_id,
            AutoPrepareNextRequest(
                creative_direction=payload.creative_direction,
                workflow_profile_id=payload.workflow_profile_id,
                seed=payload.seed,
                output_prefix=payload.output_prefix,
                latent_prefix=payload.latent_prefix,
                references=payload.references,
                reference_preset_id=payload.reference_preset_id,
                video_context=payload.video_context,
                audio_context=payload.audio_context,
            ),
            request,
        )
    except HTTPException:
        raise
    return ApproveAndPrepareNextResponse(
        approval=approval,
        preparation=preparation,
    )


@router.post(
    "/{candidate_id}/reject",
    response_model=CandidateReviewActionResponse,
    summary="[PHASE_A_ONLY_ADMIN_OPERATION] Reject without regeneration",
)
async def reject_review_candidate(
    candidate_id: uuid.UUID,
    payload: CandidateRejectRequest,
    request: Request,
) -> CandidateReviewActionResponse:
    """PHASE_A_ONLY_ADMIN_OPERATION.

    F9 Section 4: commits the rejection and creates the durable Phase B
    regeneration command in ``PENDING`` status, but does not execute it
    inline — the background poller picks it up later. Normal Desktop
    production MUST use ``/reject-and-retry``; normal Discord/Autopilot
    flows call ``execute_review_command`` directly with
    ``execute_phase_b=True`` for immediate execution. Do not wire this
    route into any new normal production UI path.
    """
    from h3_studio.production.review_command_service import (
        ReviewCommandError,
        execute_review_command,
    )

    factory = _session_factory(request)
    try:
        await execute_review_command(
            request,
            candidate_id,
            action="reject",
            reason=build_rejection_reason(payload.reasons, free_text=payload.reason),
            notes=payload.review_notes,
            idempotency_key=f"review:reject:{candidate_id}",
            source="LEGACY_API",
            execute_phase_b=False,
        )
    except (ReviewCommandError, CandidateReviewError) as exc:
        _raise_review_http_error(exc)

    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate not found")
        return _action_response(candidate)


class RejectAndRetryRequest(BaseModel):
    reasons: list[str] = Field(default_factory=list)
    reason: str | None = None
    review_notes: str | None = None
    retry_action: RetryAction | None = None

    @model_validator(mode="after")
    def require_reason(self) -> RejectAndRetryRequest:
        if not build_rejection_reason(self.reasons, free_text=self.reason):
            raise ValueError("at least one rejection reason is required")
        return self


@router.post(
    "/{candidate_id}/approve-and-continue",
    response_model=CandidateReviewActionResponse,
)
async def approve_and_continue(
    candidate_id: uuid.UUID,
    payload: CandidateApproveRequest,
    request: Request,
) -> CandidateReviewActionResponse:
    factory = _session_factory(request)

    # Desktop and external review channels share the same authoritative
    # command boundary.
    from h3_studio.production.review_command_service import (
        ReviewCommandError,
        execute_review_command,
    )

    ending_confirmation = payload.ending_confirmation
    if ending_confirmation is None and payload.actual_ending_state is not None:
        ending_confirmation = "EDITED_ACTUAL"
    if ending_confirmation is None and payload.checklist.get("ending_matches_planned") is True:
        ending_confirmation = "MATCHES_PLANNED"
    if ending_confirmation not in {"MATCHES_PLANNED", "EDITED_ACTUAL"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="explicit ending confirmation is required before approval",
        )
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        selected_memory_deltas = _resolve_review_memory_deltas(session, candidate, payload)
    evidence = ReviewEvidence(
        candidate_id=str(candidate_id),
        qc_results=dict(payload.checklist),
        confirmed_event_ids=payload.confirmed_event_ids,
        ending_confirmation=ending_confirmation,
        actual_ending_state=(
            dict(payload.actual_ending_state)
            if ending_confirmation == "EDITED_ACTUAL" and payload.actual_ending_state
            else None
        ),
        actual_first_speaker=payload.actual_first_speaker,
        actual_last_speaker=payload.actual_last_speaker,
        exit_condition_met=payload.exit_condition_met,
        notes=payload.review_notes,
        confirmed_memory_deltas=selected_memory_deltas,
    )

    try:
        command_result = await execute_review_command(
            request,
            candidate_id,
            action="approve",
            actual_ending_state=payload.actual_ending_state,
            checklist=dict(payload.checklist),
            review_evidence=evidence,
            idempotency_key=f"review:approve:{candidate_id}",
            source="DESKTOP",
        )
    except (ReviewCommandError, CandidateApprovalError) as exc:
        _raise_review_http_error(exc)
    with factory() as session:
        cand = session.get(Candidate, candidate_id)
        if cand is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        response = _action_response(cand)
        return response.model_copy(
            update={
                "auto_next_run_id": (
                    uuid.UUID(command_result["auto_run_id"])
                    if command_result.get("auto_run_id")
                    else None
                ),
                "auto_next_status": command_result.get("auto_status"),
                "auto_candidate_id": (
                    uuid.UUID(command_result["auto_candidate_id"])
                    if command_result.get("auto_candidate_id")
                    else None
                ),
            }
        )


@router.post(
    "/{candidate_id}/reject-and-retry",
)
async def reject_and_retry(
    candidate_id: uuid.UUID,
    payload: RejectAndRetryRequest,
    request: Request,
    provider_factory: Annotated[LLMProviderFactory, Depends(get_llm_provider_factory)],
) -> Any:
    factory = _session_factory(request)
    settings = request.app.state.settings
    reason = build_rejection_reason(payload.reasons, free_text=payload.reason)
    if not reason:
        raise HTTPException(status_code=422, detail="at least one rejection reason is required")

    # Speaker Fix is still an advanced retry choice, but it must use the same
    # durable review/Phase-B command as every other rejection.  Keep the
    # START eligibility check here because 22/5 is meaningful only for a
    # continuation clip; the actual LLM planning and render submission happen
    # in the shared orchestrator below.
    if payload.retry_action is RetryAction.SPEAKER_FIX_5CTX:
        with factory() as session:
            candidate = session.get(Candidate, candidate_id)
            if candidate is None:
                raise HTTPException(status_code=404, detail="candidate does not exist")
            if candidate.clip.clip_index == 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Speaker Fix (22/5 context) is not eligible for START clips (Clip 1).",
                )
        from h3_studio.production.review_command_service import (
            ReviewCommandError,
            execute_review_command,
        )

        reason = reason or "SPEAKER_CARRYOVER"
        try:
            return await execute_review_command(
                request,
                candidate_id,
                action="reject",
                reason=reason,
                notes=payload.review_notes,
                idempotency_key=f"review:reject:{candidate_id}",
                source="DESKTOP",
                retry_action=payload.retry_action,
            )
        except (ReviewCommandError, CandidateReviewError) as exc:
            _raise_review_http_error(exc)

    # Normal GUI rejection uses the same decision/Phase-B command boundary as
    # Discord. Speaker-fix remains an explicit advanced recovery path below.
    if str(payload.retry_action or "") != RetryAction.SPEAKER_FIX_5CTX.value:
        from h3_studio.production.review_command_service import (
            ReviewCommandError,
            execute_review_command,
        )

        try:
            result = await execute_review_command(
                request,
                candidate_id,
                action="reject",
                reason=reason,
                notes=payload.review_notes,
                idempotency_key=f"review:reject:{candidate_id}",
                source="DESKTOP",
                retry_action=payload.retry_action,
            )
        except (ReviewCommandError, CandidateReviewError) as exc:
            _raise_review_http_error(exc)
        return result

    with factory() as session:
        try:
            rejected = reject_candidate(
                session,
                candidate_id,
                reason="; ".join(payload.reasons),
                review_notes=payload.review_notes,
            )
            cand = session.get(Candidate, candidate_id)
            if cand is not None:
                cand.rejection_reason = "; ".join(payload.reasons)
                cand.review_notes = payload.review_notes
                if payload.retry_action:
                    cand.retry_action = payload.retry_action
            session.commit()
        except CandidateReviewError as exc:
            _raise_review_http_error(exc)

        enqueue_notification(
            session,
            event_key=f"auto-regeneration-started:{candidate_id}",
            event_type="AUTO_REGENERATION_STARTED",
            severity="INFO",
            title="Candidate regeneration started",
            body="The rejected Candidate is being regenerated for the same Clip.",
            target={"candidate_id": str(candidate_id), "clip_id": str(rejected.clip_id)},
            channels=("desktop", "telegram"),
        )
        session.commit()

    retry_action = payload.retry_action or RetryAction.REROLL

    if retry_action == RetryAction.REROLL:
        from h3_studio.api.routes.review_retry import reroll_review_candidate

        return await reroll_review_candidate(candidate_id, request)

    elif retry_action == RetryAction.REWRITE:
        with factory() as session:
            parent = session.get(Candidate, candidate_id)
            if parent is None:
                raise HTTPException(status_code=404, detail="candidate does not exist")
            from h3_studio.production.candidate_retry import (
                CandidateRerollError,
                require_fresh_v3_composition_for_rewrite,
            )
            try:
                require_fresh_v3_composition_for_rewrite(parent)
            except CandidateRerollError as exc:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
            clip = parent.clip
            episode = clip.episode

        critique_issues = []
        for reason in payload.reasons:
            critique_issues.append({"severity": "CRITICAL", "message": reason, "path": "ClipSpec"})
        if payload.review_notes:
            critique_issues.append(
                {"severity": "CRITICAL", "message": payload.review_notes, "path": "ClipSpec"}
            )

        critique = {"passed": False, "issues": critique_issues}

        try:
            from h3_studio.planning.schemas import ExecutableClipSpec
            from h3_studio.story.speech_authority import beat_speech_authority

            parent_spec = ExecutableClipSpec.model_validate(parent.clip_spec_json)

            # LF2-R4T-F15-G: this is a live production repair path (unlike
            # the standalone /repair-clip-spec preview tool) -- resolve the
            # real Beat's SpeechRequirement so the repaired ClipSpec cannot
            # silently contradict story authority.
            with factory() as authority_session:
                authority_clip = authority_session.get(Clip, clip.id)
                beat = (
                    authority_session.get(Beat, authority_clip.beat_id)
                    if authority_clip is not None and authority_clip.beat_id is not None
                    else None
                )
                resolved_speech_requirement = beat_speech_authority(beat).speech_requirement

            provider_context = open_llm_provider(provider_factory)
            provider = await provider_context.__aenter__()
            service = PlanningService(provider)
            repaired_spec = await service.repair_clip_spec(
                parent_spec,
                critique,
                human_feedback="; ".join(payload.reasons)
                + (f" | {payload.review_notes}" if payload.review_notes else ""),
                speech_requirement=resolved_speech_requirement,
            )
        except Exception as exc:
            if "provider_context" in locals():
                await provider_context.__aexit__(None, None, None)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"REWRITE failed during LLM repair: {exc}",
            ) from exc

        with factory() as session:
            parent = session.get(Candidate, candidate_id)
            if parent is None:
                raise HTTPException(status_code=404, detail="parent candidate not found")
            clip = parent.clip
            episode = clip.episode

            from h3_studio.production.candidate_retry import (
                FreshV3RewriteRequest,
                prepare_fresh_v3_rewrite,
            )
            from h3_studio.production.prompt_composer import LLMProviderPromptComposer

            # The Composer is opened only for a V3 REWRITE.  REROLL and
            # SPEAKER_FIX never enter this branch and therefore never need an
            # active model/provider.
            try:
                prepared = await prepare_fresh_v3_rewrite(
                    session,
                    _workflow_injector(settings),
                    FreshV3RewriteRequest(
                        parent_candidate_id=parent.id,
                        rewritten_spec=repaired_spec,
                        seed=(parent.seed or 1000) + 1,
                        composer=LLMProviderPromptComposer(provider),
                    ),
                )
            except Exception:
                await provider_context.__aexit__(None, None, None)
                raise
            await provider_context.__aexit__(None, None, None)
            from h3_studio.integrations.comfyui.client import ComfyUIClient
            from h3_studio.production.candidate_generation import (
                queue_prepared_candidate_generation,
                restore_prepared_candidate_generation,
                submit_prepared_candidate_generation,
            )

            queue_prepared_candidate_generation(session, prepared.candidate.id)
            restored = restore_prepared_candidate_generation(session, prepared.candidate.id)
            async with ComfyUIClient(
                settings.comfyui_base_url,
                timeout_sec=settings.comfyui_timeout_sec,
            ) as client:
                await submit_prepared_candidate_generation(
                    session, client, restored,
                    comfyui_root=settings.resolved_h3_compatibility_root,
                )
            session.commit()

            return CandidateRerollActionResponse(
                parent_candidate_id=parent.id,
                candidate_id=prepared.candidate.id,
                clip_id=clip.id,
                candidate_number=prepared.candidate.candidate_number,
                seed=prepared.candidate.seed,
                retry_action=RetryAction.REWRITE,
                candidate_status=prepared.candidate.status,
                clip_status=clip.status,
                render_job_id=prepared.render_job.id,
                render_job_status=prepared.render_job.status,
                external_job_id=None,
                canonical_candidate_id=None,
            )

    elif retry_action == RetryAction.SPEAKER_FIX_5CTX:  # type: ignore[comparison-overlap]
        with factory() as session:
            parent = session.get(Candidate, candidate_id)
            if parent is None:
                raise HTTPException(status_code=404, detail="parent candidate not found")
            clip = parent.clip
            episode = clip.episode

            from h3_studio.production.reference_authority import (
                reference_preset_injections,
                resolve_effective_reference_preset,
            )
            from h3_studio.production.workflow_selection import resolve_candidate_workflow
            from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

            profiles = ensure_builtin_workflow_profiles(session, episode.project)
            selection = resolve_candidate_workflow(
                episode.project,
                episode,
                clip_index=clip.clip_index,
                profiles=profiles,
                session=session,
            )
            if clip.clip_index == 1 or selection.role == "START":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Speaker Fix (22/5 context) is not eligible for START clips (Clip 1).",
                )

            preset = None
            preset_id = parent.manual_override_json.get("reference_preset_id")
            if preset_id:
                preset = session.get(ReferencePreset, uuid.UUID(str(preset_id)))
            if preset is None:
                preset = resolve_effective_reference_preset(session, episode.project_id)
            references = reference_preset_injections(session, preset)

            from h3_studio.planning.schemas import ExecutableClipSpec

            parent_spec = ExecutableClipSpec.model_validate(parent.clip_spec_json)

            if parent.workflow_profile_id is None:
                raise HTTPException(status_code=400, detail="parent has no workflow profile")

            with compiler_owns_timing(uses_v31(session, clip.id)):
                generation_request = await build_candidate_generation_request(
                    clip_id=clip.id,
                    workflow_profile_id=parent.workflow_profile_id,
                    spec=parent_spec,
                    seed=(parent.seed or 1000) + 2,
                    output_prefix=parent.output_metadata_json.get(
                        "output_prefix", "h3_studio/candidates"
                    ),
                    latent_prefix=parent.output_metadata_json.get("latent_prefix", "h3_studio/latents"),
                    references=references,
                    video_context=22,
                    audio_context=5,
                    ref_image_size=parent.manual_override_json.get("ref_image_size", "match"),
                    workflow_set_key=selection.workflow_set.key,
                    workflow_role=selection.role,
                    reference_preset_id=preset.id if preset else None,
                    retry_action=RetryAction.SPEAKER_FIX_5CTX,
                    creative_context_provenance=dict(parent.qc_review_json or {}).get("provenance"),
                )

            generation_request = maybe_apply_v31(session, generation_request)
            from h3_studio.production.candidate_generation import prepare_candidate_generation

            prepared = prepare_candidate_generation(
                session,
                _workflow_injector(settings),
                generation_request,
            )
            session.commit()

            return CandidateRerollActionResponse(
                parent_candidate_id=parent.id,
                candidate_id=prepared.candidate.id,
                clip_id=clip.id,
                candidate_number=prepared.candidate.candidate_number,
                seed=prepared.candidate.seed,
                retry_action=RetryAction.SPEAKER_FIX_5CTX,
                candidate_status=prepared.candidate.status,
                clip_status=clip.status,
                render_job_id=prepared.render_job.id,
                render_job_status=prepared.render_job.status,
                external_job_id=None,
                canonical_candidate_id=None,
            )


class SelectForReviewRequest(BaseModel):
    review_notes: str | None = None


@router.post(
    "/{candidate_id}/select-for-review",
    response_model=CandidateReviewActionResponse,
    summary="Restore a rendered Candidate back to REVIEW_PENDING for best-of-N review",
)
def select_candidate_for_review_endpoint(
    candidate_id: uuid.UUID,
    request: Request,
    payload: SelectForReviewRequest | None = None,
) -> CandidateReviewActionResponse:
    """Restore an earlier rendered Candidate to REVIEW_PENDING before Clip canonicalization."""
    factory = _session_factory(request)
    with factory() as session:
        try:
            candidate = select_candidate_for_review(
                session,
                candidate_id,
                review_notes=payload.review_notes if payload is not None else None,
            )
        except CandidateReviewError as exc:
            _raise_review_http_error(exc)
        return _action_response(candidate)


class ResolveLegacyEndingRequest(BaseModel):
    actual_ending_state: dict[str, Any]


@router.post(
    "/{candidate_id}/resolve-legacy-ending",
)
def resolve_legacy_ending(
    candidate_id: uuid.UUID,
    payload: ResolveLegacyEndingRequest,
    request: Request,
) -> dict[str, Any]:
    from h3_studio.audit_log import record_operator_audit

    factory = _session_factory(request)
    with factory() as session:
        candidate = session.get(Candidate, candidate_id)
        if candidate is None:
            raise HTTPException(status_code=404, detail="candidate does not exist")
        clip = candidate.clip
        if clip is None:
            raise HTTPException(status_code=404, detail="clip does not exist")

        clip.actual_ending_state_json = payload.actual_ending_state

        record_operator_audit(
            session,
            action="resolve_continuation_snapshot",
            source="STUDIO",
            actor_id=None,
            resource_type="clip",
            resource_id=str(clip.id),
            outcome="SUCCEEDED",
            detail={"actual_ending_state": payload.actual_ending_state},
        )
        session.commit()
        return {
            "status": "SUCCESS",
            "clip_id": str(clip.id),
            "actual_ending_state": clip.actual_ending_state_json,
        }
