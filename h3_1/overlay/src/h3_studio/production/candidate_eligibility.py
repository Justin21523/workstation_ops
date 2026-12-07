from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from h3_studio.domain.enums import CandidateStatus, ClipStatus, RenderJobStatus

if TYPE_CHECKING:
    from h3_studio.db.models import Candidate


class ActionEligibility(BaseModel):
    eligible: bool
    reasons: list[str] = Field(default_factory=list)


class CandidateActionEligibilityResponse(BaseModel):
    candidate_id: uuid.UUID
    clip_id: uuid.UUID
    candidate_status: CandidateStatus
    clip_status: ClipStatus
    is_canonical: bool
    has_canonical_candidate: bool
    canonical_candidate_id: uuid.UUID | None
    approve: ActionEligibility
    reroll: ActionEligibility
    rewrite: ActionEligibility
    speaker_fix: ActionEligibility
    infrastructure_retry: ActionEligibility


def evaluate_candidate_action_eligibility(
    candidate: Candidate,
) -> CandidateActionEligibilityResponse:
    clip = candidate.clip
    is_canonical = clip.canonical_candidate_id == candidate.id
    has_canonical = clip.canonical_candidate_id is not None
    active_jobs = [
        j
        for j in candidate.render_jobs
        if j.status
        in (RenderJobStatus.QUEUED, RenderJobStatus.SUBMITTED, RenderJobStatus.RUNNING)
    ]
    has_active_render = len(active_jobs) > 0

    # 1. APPROVE
    approve_reasons: list[str] = []
    if candidate.status is not CandidateStatus.REVIEW_PENDING:
        approve_reasons.append(
            f"Candidate status is {candidate.status.value}; only REVIEW_PENDING can be approved."
        )
    if has_canonical and not is_canonical:
        approve_reasons.append(
            f"Clip already has an approved canonical candidate ({clip.canonical_candidate_id})."
        )
    if not candidate.video_path:
        approve_reasons.append("Rendered video artifact is not available.")
    can_approve = len(approve_reasons) == 0

    # 2. REROLL
    reroll_reasons: list[str] = []
    if has_canonical:
        reroll_reasons.append(
            "Cannot reroll a Clip that already has an approved canonical candidate."
        )
    if candidate.status not in (
        CandidateStatus.REVIEW_PENDING,
        CandidateStatus.REJECTED,
        CandidateStatus.FAILED,
    ):
        reroll_reasons.append(
            f"Reroll requires REVIEW_PENDING, REJECTED, or FAILED status (current: {candidate.status.value})."
        )
    if has_active_render:
        reroll_reasons.append("An active render job is currently running for this candidate.")
    can_reroll = len(reroll_reasons) == 0

    # 3. REWRITE
    rewrite_reasons: list[str] = []
    if has_canonical:
        rewrite_reasons.append(
            "Cannot rewrite a Clip that already has an approved canonical candidate."
        )
    if candidate.status not in (CandidateStatus.REVIEW_PENDING, CandidateStatus.REJECTED):
        rewrite_reasons.append(
            f"Rewrite requires REVIEW_PENDING or REJECTED status (current: {candidate.status.value})."
        )
    if has_active_render:
        rewrite_reasons.append("An active render job is currently running for this candidate.")
    can_rewrite = len(rewrite_reasons) == 0

    # 4. SPEAKER FIX
    speaker_fix_reasons: list[str] = []
    if has_canonical:
        speaker_fix_reasons.append("Cannot perform speaker fix on a canonical Clip.")
    if clip.clip_index <= 1:
        speaker_fix_reasons.append(
            "Speaker Fix (22/5 context) is not eligible for START clips (Clip 1)."
        )
    if candidate.status not in (CandidateStatus.REVIEW_PENDING, CandidateStatus.REJECTED):
        speaker_fix_reasons.append(
            f"Speaker fix requires REVIEW_PENDING or REJECTED status (current: {candidate.status.value})."
        )
    if has_active_render:
        speaker_fix_reasons.append("An active render job is currently running for this candidate.")
    spec_json = candidate.clip_spec_json or {}
    dialogue_turns = spec_json.get("dialogue_turns") or []
    references = (
        (candidate.workflow_snapshot_json or {}).get("metadata", {}).get("references", [])
    )
    has_speaker_context = bool(dialogue_turns) or any(
        isinstance(r, dict) and r.get("kind") == "VOICE" for r in references
    )
    if not has_speaker_context:
        speaker_fix_reasons.append(
            "Clip has no dialogue or voice references (silent clip without speaker context)."
        )
    can_speaker_fix = len(speaker_fix_reasons) == 0

    # 5. INFRASTRUCTURE RETRY
    infra_reasons: list[str] = []
    if has_canonical:
        infra_reasons.append("Cannot retry a Candidate on a canonical Clip.")
    if candidate.status is not CandidateStatus.FAILED:
        infra_reasons.append(
            f"Infrastructure retry requires status FAILED (current: {candidate.status.value})."
        )
    if any(
        v
        for v in (
            candidate.video_path,
            candidate.latent_path,
            candidate.canonical_video_path,
            candidate.canonical_latent_path,
        )
    ):
        infra_reasons.append("Candidate has output artifacts; not an infrastructure execution failure.")
    if has_active_render:
        infra_reasons.append("Candidate has an active render attempt.")
    if not candidate.render_jobs or any(
        j.status is not RenderJobStatus.FAILED for j in candidate.render_jobs
    ):
        infra_reasons.append("Infrastructure retry requires only FAILED render attempts.")
    if candidate.seed is None:
        infra_reasons.append("Candidate has no reusable seed.")
    can_infra_retry = len(infra_reasons) == 0

    return CandidateActionEligibilityResponse(
        candidate_id=candidate.id,
        clip_id=clip.id,
        candidate_status=candidate.status,
        clip_status=clip.status,
        is_canonical=is_canonical,
        has_canonical_candidate=has_canonical,
        canonical_candidate_id=clip.canonical_candidate_id,
        approve=ActionEligibility(eligible=can_approve, reasons=approve_reasons),
        reroll=ActionEligibility(eligible=can_reroll, reasons=reroll_reasons),
        rewrite=ActionEligibility(eligible=can_rewrite, reasons=rewrite_reasons),
        speaker_fix=ActionEligibility(eligible=can_speaker_fix, reasons=speaker_fix_reasons),
        infrastructure_retry=ActionEligibility(eligible=can_infra_retry, reasons=infra_reasons),
    )
