"""LF2-R4T-F14-Q4 -- canonical, serializable production-quality evidence
bundle for one Candidate.

Ground rule throughout: prefer honest ``NOT_AVAILABLE`` over a
plausible-looking but historically unproven reconstruction. Every
reconstructive field carries explicit provenance (see ``EvidenceProvenance``)
so a reader never mistakes a deterministic recomputation for a persisted
historical fact, or a "what would current policy do" recomputation for
"what actually happened to this Candidate."

This does not persist anything (no new table, no migration) -- it is a
pure read/build function over already-existing rows, intended as the
schema/view F14-H's future live evidence writer will persist from.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    DialogueContinuationSegmentRecord,
    PipelineRun,
)
from h3_studio.domain.enums import (
    FailureDomain,
    FailureOrigin,
    FailureOriginBasis,
    RetryAction,
)
from h3_studio.domain.invariants import DomainInvariantError, resolve_continuation_source
from h3_studio.production.failure_router import (
    base_failure_origin_for_code,
    failure_domain_for_code,
    normalize_raw_failure_code,
    resolve_failure_origin,
    route_failure,
)

EVIDENCE_SCHEMA_VERSION = 1

# LF2-R4T-F14-Q4: honest epistemology for every reconstructive field --
# never a bare value with no provenance.
Provenance = str
PERSISTED_CANDIDATE: Provenance = "PERSISTED_CANDIDATE"
PERSISTED_CLIP: Provenance = "PERSISTED_CLIP"
PERSISTED_CONTINUATION_SEGMENT: Provenance = "PERSISTED_CONTINUATION_SEGMENT"
PERSISTED_PIPELINE_RUN_MATCHED: Provenance = "PERSISTED_PIPELINE_RUN_MATCHED"
DETERMINISTIC_RECOMPUTATION: Provenance = "DETERMINISTIC_RECOMPUTATION"
NOT_AVAILABLE: Provenance = "NOT_AVAILABLE"


class PlanningEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    architecture: str | None = None
    dialogue_mode: str | None = None
    observed_attempt: int | None = None


class LineageEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    parent_candidate_id: str | None = None
    previous_canonical_candidate_id: str | None = None
    continuation_id: str | None = None
    segment_index: int | None = None


class ProductionContractEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workflow_profile_id: str | None = None
    workflow_profile_version: int | None = None
    production_contract_hash: str | None = None
    prompt_sha256: str | None = None


class FailureEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    raw_failure_code: str | None = None
    normalized_failure_code: str | None = None
    legacy_failure_domain: str | None = None
    base_failure_origin: str | None = None
    resolved_failure_origin: str | None = None
    failure_origin_basis: str | None = None
    evaluator_type: str | None = None


class RoutingEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # OBSERVED: real, persisted historical facts about THIS Candidate.
    observed_retry_action: str | None = None
    observed_retry_attempt: int | None = None
    observed_retry_max_attempts: int | None = None
    # POLICY: what route_failure() says CURRENT policy would do NOW --
    # never presented as, or confused with, historical fact.
    policy_route_action_now: str | None = None
    policy_max_attempts_now: int | None = None
    speaker_fix_eligible: bool | None = None
    speaker_fix_used: bool | None = None


class DispositionEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: str
    approved_at: str | None = None
    rejected_at: str | None = None
    superseded_at: str | None = None
    superseded_reason: str | None = None
    canonical_promotion_result: bool | None = None


class ProductionQualityEvidenceBundle(BaseModel):
    """One Candidate's full reconstructible production-quality evidence.
    Never fabricates a missing value -- see ``evidence_provenance``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = EVIDENCE_SCHEMA_VERSION
    evidence_semantic_sha256: str

    project_id: str
    episode_id: str
    beat_id: str | None
    clip_id: str
    candidate_id: str
    candidate_number: int

    planning: PlanningEvidence
    lineage: LineageEvidence
    production_contract: ProductionContractEvidence
    failure: FailureEvidence
    routing: RoutingEvidence
    disposition: DispositionEvidence

    evidence_provenance: dict[str, str] = Field(default_factory=dict)

    def semantic_dump(self) -> dict[str, Any]:
        """The exact dict the semantic hash is computed over -- every field
        except the hash itself."""
        data = self.model_dump(mode="json")
        data.pop("evidence_semantic_sha256", None)
        return data


def _semantic_hash(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()


def _resolve_planning_evidence(
    session: Session, candidate: Candidate
) -> tuple[PlanningEvidence, str]:
    # LF2-R4T-F14-Q4 sec.14: NEVER "latest PipelineRun" -- only an exact
    # Candidate.id == PipelineRun.candidate_id FK match counts.
    run = session.scalar(
        select(PipelineRun)
        .where(PipelineRun.candidate_id == candidate.id)
        .order_by(PipelineRun.completed_at.desc().nulls_last(), PipelineRun.started_at.desc().nulls_last())
    )
    if run is None:
        return PlanningEvidence(), NOT_AVAILABLE
    evidence = dict(run.planning_evidence_json or {})
    if not evidence:
        return PlanningEvidence(), NOT_AVAILABLE
    attempts = evidence.get("attempts")
    return (
        PlanningEvidence(
            architecture=evidence.get("architecture"),
            dialogue_mode=evidence.get("effective_dialogue_mode") or evidence.get("stage_a_dialogue_mode"),
            observed_attempt=len(attempts) if isinstance(attempts, list) else None,
        ),
        PERSISTED_PIPELINE_RUN_MATCHED,
    )


def _resolve_lineage_evidence(
    session: Session, candidate: Candidate, clip: Clip
) -> tuple[LineageEvidence, dict[str, str]]:
    provenance: dict[str, str] = {}
    previous_canonical_candidate_id: str | None = None
    try:
        source = resolve_continuation_source(session, clip)
        previous_canonical_candidate_id = str(source.id)
        provenance["lineage.previous_canonical_candidate_id"] = PERSISTED_CLIP
    except DomainInvariantError:
        # Clip 1 (no continuation source) or the continuation chain is not
        # yet resolvable -- honestly NOT_AVAILABLE, never guessed.
        provenance["lineage.previous_canonical_candidate_id"] = NOT_AVAILABLE

    segment = session.scalar(
        select(DialogueContinuationSegmentRecord).where(
            DialogueContinuationSegmentRecord.approved_candidate_id == candidate.id
        )
    )
    if segment is not None:
        continuation_id: str | None = segment.continuation_id
        segment_index: int | None = segment.segment_index
        provenance["lineage.continuation_id"] = PERSISTED_CONTINUATION_SEGMENT
        provenance["lineage.segment_index"] = PERSISTED_CONTINUATION_SEGMENT
    else:
        continuation_id = None
        segment_index = None
        provenance["lineage.continuation_id"] = NOT_AVAILABLE
        provenance["lineage.segment_index"] = NOT_AVAILABLE

    provenance["lineage.parent_candidate_id"] = (
        PERSISTED_CANDIDATE if candidate.parent_candidate_id else NOT_AVAILABLE
    )
    return (
        LineageEvidence(
            parent_candidate_id=str(candidate.parent_candidate_id) if candidate.parent_candidate_id else None,
            previous_canonical_candidate_id=previous_canonical_candidate_id,
            continuation_id=continuation_id,
            segment_index=segment_index,
        ),
        provenance,
    )


def _resolve_production_contract_evidence(candidate: Candidate) -> ProductionContractEvidence:
    metadata = (candidate.workflow_snapshot_json or {}).get("metadata") or {}
    prompt_sha256 = metadata.get("prompt_sha256") if isinstance(metadata, dict) else None
    return ProductionContractEvidence(
        workflow_profile_id=str(candidate.workflow_profile_id) if candidate.workflow_profile_id else None,
        workflow_profile_version=candidate.workflow_profile_version,
        production_contract_hash=candidate.production_contract_hash,
        prompt_sha256=prompt_sha256,
    )


def _resolve_failure_evidence(candidate: Candidate) -> FailureEvidence:
    qc = candidate.qc_review_json or {}
    raw_code = qc.get("failure_code") or candidate.rejection_reason
    if not raw_code:
        return FailureEvidence()
    observation = normalize_raw_failure_code(str(raw_code))
    normalized = observation.normalized_failure_code
    legacy_domain: FailureDomain | None = failure_domain_for_code(normalized.value) if normalized else None
    base_origin: FailureOrigin | None = None
    resolved_origin: FailureOrigin | None = None
    basis: FailureOriginBasis | None = None
    if normalized is not None:
        base_origin = base_failure_origin_for_code(normalized.value)
        component_evidence = qc.get("candidate_quality_report", {}).get("components") if isinstance(qc.get("candidate_quality_report"), dict) else None
        resolved_origin, basis = resolve_failure_origin(
            normalized.value,
            raw_message=str(raw_code),
            component_evidence=component_evidence if isinstance(component_evidence, dict) else None,
        )
    report = (qc.get("candidate_quality_report") or {}) if isinstance(qc, dict) else {}
    components = report.get("components") if isinstance(report, dict) else None
    evaluator_type = None
    if isinstance(components, dict):
        for component in components.values():
            if isinstance(component, dict) and component.get("evaluator_type"):
                evaluator_type = str(component["evaluator_type"])
                break
    return FailureEvidence(
        raw_failure_code=observation.raw_failure_code,
        normalized_failure_code=normalized.value if normalized else None,
        legacy_failure_domain=legacy_domain.value if legacy_domain else None,
        base_failure_origin=base_origin.value if base_origin else None,
        resolved_failure_origin=resolved_origin.value if resolved_origin else None,
        failure_origin_basis=basis.value if basis else None,
        evaluator_type=evaluator_type,
    )


def _resolve_routing_evidence(candidate: Candidate, clip: Clip, failure: FailureEvidence) -> RoutingEvidence:
    # OBSERVED: a real persisted fact about this exact Candidate.
    observed_retry_action = candidate.retry_action.value if candidate.retry_action else None
    speaker_fix_used = candidate.retry_action is RetryAction.SPEAKER_FIX_5CTX
    speaker_fix_eligible = clip.clip_index > 1

    policy_action: str | None = None
    policy_max_attempts: int | None = None
    if failure.normalized_failure_code:
        decision = route_failure(
            failure.normalized_failure_code,
            speaker_fix_eligible=speaker_fix_eligible,
            already_used_speaker_fix=speaker_fix_used,
        )
        policy_action = decision.action
        policy_max_attempts = decision.max_attempts

    return RoutingEvidence(
        observed_retry_action=observed_retry_action,
        # Observed attempt/max-attempts require a persisted per-Candidate
        # attempt counter this repository does not have today -- honestly
        # NOT_AVAILABLE (None) rather than recomputed from current policy.
        observed_retry_attempt=None,
        observed_retry_max_attempts=None,
        policy_route_action_now=policy_action,
        policy_max_attempts_now=policy_max_attempts,
        speaker_fix_eligible=speaker_fix_eligible,
        speaker_fix_used=speaker_fix_used,
    )


def _resolve_disposition_evidence(clip: Clip, candidate: Candidate) -> DispositionEvidence:
    canonical_promotion_result: bool | None = None
    if clip.canonical_candidate_id is not None:
        canonical_promotion_result = clip.canonical_candidate_id == candidate.id
    return DispositionEvidence(
        status=candidate.status.value,
        approved_at=candidate.approved_at.isoformat() if candidate.approved_at else None,
        rejected_at=candidate.rejected_at.isoformat() if candidate.rejected_at else None,
        superseded_at=candidate.superseded_at.isoformat() if candidate.superseded_at else None,
        superseded_reason=candidate.superseded_reason,
        canonical_promotion_result=canonical_promotion_result,
    )


def build_production_quality_evidence_bundle(
    session: Session, candidate: Candidate
) -> ProductionQualityEvidenceBundle:
    """Build the one canonical evidence view for ``candidate``. Pure read --
    never mutates the session, never persists anything."""
    clip = candidate.clip
    if clip is None:
        raise ValueError("EVIDENCE_BUNDLE_REQUIRES_CLIP: candidate has no clip")
    episode = clip.episode

    planning, planning_provenance = _resolve_planning_evidence(session, candidate)
    lineage, lineage_provenance = _resolve_lineage_evidence(session, candidate, clip)
    production_contract = _resolve_production_contract_evidence(candidate)
    failure = _resolve_failure_evidence(candidate)
    routing = _resolve_routing_evidence(candidate, clip, failure)
    disposition = _resolve_disposition_evidence(clip, candidate)

    provenance: dict[str, str] = {
        "planning": planning_provenance,
        **lineage_provenance,
        "production_contract": (
            PERSISTED_CANDIDATE if production_contract.production_contract_hash else NOT_AVAILABLE
        ),
        "routing.observed_retry_attempt": NOT_AVAILABLE,
        "routing.observed_retry_max_attempts": NOT_AVAILABLE,
        "routing.policy_route_action_now": DETERMINISTIC_RECOMPUTATION if routing.policy_route_action_now else NOT_AVAILABLE,
        "routing.speaker_fix_eligible": DETERMINISTIC_RECOMPUTATION,
        "routing.speaker_fix_used": PERSISTED_CANDIDATE,
        "disposition.canonical_promotion_result": (
            PERSISTED_CLIP if disposition.canonical_promotion_result is not None else NOT_AVAILABLE
        ),
    }

    bundle_without_hash = ProductionQualityEvidenceBundle(
        evidence_semantic_sha256="",
        project_id=str(episode.project_id),
        episode_id=str(episode.id),
        beat_id=str(clip.beat_id) if clip.beat_id else None,
        clip_id=str(clip.id),
        candidate_id=str(candidate.id),
        candidate_number=candidate.candidate_number,
        planning=planning,
        lineage=lineage,
        production_contract=production_contract,
        failure=failure,
        routing=routing,
        disposition=disposition,
        evidence_provenance=provenance,
    )
    semantic_hash = _semantic_hash(bundle_without_hash.semantic_dump())
    return bundle_without_hash.model_copy(update={"evidence_semantic_sha256": semantic_hash})
