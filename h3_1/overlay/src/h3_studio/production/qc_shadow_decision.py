"""Batch M0 -- capability-aware SHADOW QC decision foundation.

This module is a PURE, non-authoritative POLICY LAYER over already-
qualified evidence. It performs no I/O, no database access, no model
inference, and (critically) no production action of any kind -- it only
reads already-built, already-qualified typed evidence objects from prior
batches (R1's ``FaceTrackObservation``, R3's ``SpeakerMouthFusionEvidence``/
``VoiceReferenceCompetitionResult``, L2.6C's ``TemporalContinuityEvidence``,
D1/D1-D's ``VisualQualityEvidence``) and classifies them into a compact,
machine-readable, versioned recommendation for HUMAN comparison.

Binding scope discipline (Sections 1-3, 32):
  - ``QCJob``/``QCJobEvent``/``CandidateQualityReportRecord`` remain the
    sole PROVIDER EXECUTION evidence authority. ``QCEvidenceBundle``
    remains a projection/read model. This module is a SECOND, EVEN MORE
    DERIVED projection on top of that -- it never rewrites, recomputes,
    or replaces anything either of those already established
    (``SHADOW_DECISION_IS_EVIDENCE_AUTHORITY = FALSE``).
  - This module NEVER mutates ``Candidate.status``, ``Clip.status``,
    ``canonical_candidate_id``, actual-ending state, Beat/StoryMemory
    state, ``PipelineRun``/``RenderJob`` state. It never creates a retry,
    never submits a render, never approves, never promotes canonical
    (``SHADOW_DECISION_MUTATES_PRODUCTION = FALSE``).
  - Human review remains the sole path to any Candidate disposition
    change; nothing here is wired into
    ``production.candidate_approval.commit_verified_candidate_approval``
    or any other approval/retry transaction
    (``HUMAN_APPROVAL_AUTHORITY_UNCHANGED = TRUE``).

Frozen conclusions this module must never silently violate:
  - H3 short-turn SpeechBrain voice identity remains DIAGNOSTIC_ONLY
    (R2) -- it can never, by itself, produce a BLOCKING assessment.
  - RAFT/motion-proxy/luminance-appearance evidence remains
    DIAGNOSTIC_ONLY (L2.6C) -- large-discontinuity/appearance-jump
    proxies can never, by themselves, produce a BLOCKING assessment.
  - SyncNet raw min-distance is not a sole authority (R3) -- it never
    drives a BLOCKING assessment on its own in this module (this module
    does not even consume raw SyncNet distances directly; only R3's
    already-fused, physically-verified ``SpeakerMouthFusionEvidence``
    states are consumed).
  - Semantic visual QC and narrative QC remain PROVIDER_DEFERRED
    (D1/D1-D) -- neither can produce PASS or BLOCKING; only
    PROVIDER_DEFERRED is ever surfaced for these two dimensions in the
    CURRENT capability profile.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.production.qc_semantic_evidence import VisualQualityEvidence
from h3_studio.production.qc_speaker_mouth_fusion import (
    FaceTrackObservation,
    SpeakerMouthFusionEvidence,
    VoiceReferenceCompetitionResult,
)
from h3_studio.production.qc_temporal_continuity import TemporalContinuityEvidence

# ---------------------------------------------------------------------------
# Section 25: centralized policy versioning.
# ---------------------------------------------------------------------------

SHADOW_POLICY_ID = "h3-studio.shadow-qc-policy"
SHADOW_POLICY_VERSION = "m0-v1"

# ---------------------------------------------------------------------------
# Section 4-6: capability-aware dimensions + capability state contract.
# ---------------------------------------------------------------------------

QCPolicyDimension = Literal[
    "TECHNICAL_MEDIA", "DIALOGUE_ALIGNMENT", "VISUAL_IDENTITY", "VOICE_IDENTITY",
    "SPEAKER_MOUTH", "TEMPORAL_CONTINUITY", "SEMANTIC_VISUAL", "NARRATIVE",
]

ALL_POLICY_DIMENSIONS: tuple[QCPolicyDimension, ...] = (
    "TECHNICAL_MEDIA", "DIALOGUE_ALIGNMENT", "VISUAL_IDENTITY", "VOICE_IDENTITY",
    "SPEAKER_MOUTH", "TEMPORAL_CONTINUITY", "SEMANTIC_VISUAL", "NARRATIVE",
)

# Section 6-7: ONE reconciled status vocabulary spanning both
# qc_evidence.py's QCEvidenceStatus and D1-D's capability_status
# (PROVIDER_DEFERRED did not previously exist in QCEvidenceStatus) --
# not a second, unrelated taxonomy, a superset that names the same
# concepts the rest of the QC subsystem already uses.
CapabilityState = Literal[
    "AVAILABLE", "DIAGNOSTIC_ONLY", "PROVIDER_DEFERRED", "PROVIDER_ERROR",
    "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE",
]

DimensionAssessmentStatus = Literal[
    "PASS", "WARNING", "BLOCKING", "INSUFFICIENT_EVIDENCE",
    "PROVIDER_DEFERRED", "PROVIDER_ERROR", "NOT_APPLICABLE",
]


class CapabilityProfile(BaseModel):
    """Section 5, 36: the CURRENT machine-qualified capability state per
    dimension. A profile is a plain data value (never executable code),
    so a FUTURE profile (Section 36's simulation) can be constructed and
    unit-tested without touching this module's logic or the actual
    ACTIVE profile used by ``CURRENT_CAPABILITY_PROFILE`` below."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profile_version: str
    capabilities: dict[QCPolicyDimension, CapabilityState]

    def get(self, dimension: QCPolicyDimension) -> CapabilityState:
        return self.capabilities.get(dimension, "NOT_APPLICABLE")


# Section 5: the CURRENT, real, qualified capability state -- reflects
# every closed batch's frozen conclusion. This is the ONE profile M0
# actually uses; it must never be silently upgraded by this module.
CURRENT_CAPABILITY_PROFILE = CapabilityProfile(
    profile_version="m0-current-v1",
    capabilities={
        "TECHNICAL_MEDIA": "AVAILABLE",
        "DIALOGUE_ALIGNMENT": "AVAILABLE",
        "VISUAL_IDENTITY": "AVAILABLE",
        "VOICE_IDENTITY": "DIAGNOSTIC_ONLY",
        "SPEAKER_MOUTH": "AVAILABLE",
        "TEMPORAL_CONTINUITY": "AVAILABLE",
        "SEMANTIC_VISUAL": "PROVIDER_DEFERRED",
        "NARRATIVE": "PROVIDER_DEFERRED",
    },
)


def build_future_capability_profile_simulation() -> CapabilityProfile:
    """Section 36: proves the capability MODEL can represent a future
    state (SEMANTIC_VISUAL/NARRATIVE both AVAILABLE) once a qualified
    VLM/narrative provider exists, WITHOUT changing
    ``CURRENT_CAPABILITY_PROFILE`` or any decision logic below -- a
    future batch only needs to swap which profile is passed into
    ``build_shadow_qc_decision``, never redesign the engine itself."""
    return CapabilityProfile(
        profile_version="m0-future-simulation-v1",
        capabilities={**CURRENT_CAPABILITY_PROFILE.capabilities, "SEMANTIC_VISUAL": "AVAILABLE", "NARRATIVE": "AVAILABLE"},
    )


# Section 9-10: which dimensions may EVER produce a hard (BLOCKING)
# shadow assessment under the CURRENT capability profile. Diagnostic/
# deferred dimensions are permanently excluded regardless of their
# per-call evidence content -- this is enforced structurally (each
# dimension's own assess_* function below refuses to emit BLOCKING for
# an excluded dimension), not just documented.
HARD_BLOCKER_ELIGIBLE_DIMENSIONS: frozenset[QCPolicyDimension] = frozenset({
    "TECHNICAL_MEDIA", "DIALOGUE_ALIGNMENT", "VISUAL_IDENTITY", "SPEAKER_MOUTH", "TEMPORAL_CONTINUITY",
})
# VOICE_IDENTITY, SEMANTIC_VISUAL, NARRATIVE are permanently excluded
# while their capability is DIAGNOSTIC_ONLY / PROVIDER_DEFERRED.


class DimensionAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension: QCPolicyDimension
    capability: CapabilityState
    status: DimensionAssessmentStatus
    confidence: Literal["HIGH", "MEDIUM", "LOW", "UNKNOWN"]
    coverage: float | None = None
    reason_codes: tuple[str, ...] = ()
    details: dict[str, Any] = Field(default_factory=dict)
    note: str = ""


def _assert_status_allowed(dimension: QCPolicyDimension, status: DimensionAssessmentStatus) -> None:
    """Section 9-10 structural enforcement: raising here (a programming
    error inside THIS module, never reachable via external input) is
    preferable to silently letting a diagnostic/deferred dimension
    produce a hard blocker or a false PASS."""
    if status == "BLOCKING" and dimension not in HARD_BLOCKER_ELIGIBLE_DIMENSIONS:
        raise AssertionError(f"{dimension} is not hard-blocker-eligible under the current capability profile")


# ---------------------------------------------------------------------------
# Section 11, 33-35: SPEAKER_MOUTH policy input (reuses R3's closed
# SpeakerMouthFusionEvidence contract verbatim -- no new mouth detector).
# ---------------------------------------------------------------------------

# Section 17: coverage below this was already established (R1/R3) as the
# point where even a strong per-frame signal cannot be trusted as
# confident -- reused here verbatim, not reinvented (see
# qc_speaker_mouth_fusion.py::build_face_track_observation's own
# `coverage < 0.25` OCCLUDED gate).
_LOW_COVERAGE_THRESHOLD = 0.25

_SPEAKER_MOUTH_BLOCKING_STATES = frozenset({"WRONG_CHARACTER_MOUTH_ACTIVE", "MULTIPLE_MOUTHS_ACTIVE"})
_SPEAKER_MOUTH_REASON_CODE_BY_STATE = {
    "WRONG_CHARACTER_MOUTH_ACTIVE": "WRONG_CHARACTER_MOUTH",
    "MULTIPLE_MOUTHS_ACTIVE": "MULTIPLE_SPEECHLIKE_MOUTHS",
}


def assess_speaker_mouth(evidence: SpeakerMouthFusionEvidence | None) -> DimensionAssessment:
    capability = CURRENT_CAPABILITY_PROFILE.get("SPEAKER_MOUTH")
    if evidence is None:
        return DimensionAssessment(
            dimension="SPEAKER_MOUTH", capability=capability, status="PROVIDER_DEFERRED",
            confidence="UNKNOWN", note="speaker-mouth fusion evidence not supplied",
        )
    if "INSUFFICIENT_EVIDENCE" in evidence.states or "AMBIGUOUS_TRACKING" in evidence.states:
        return DimensionAssessment(
            dimension="SPEAKER_MOUTH", capability=capability, status="INSUFFICIENT_EVIDENCE",
            confidence="LOW", coverage=evidence.coverage, reason_codes=("LOW_OBSERVABILITY",),
            note="face/mouth tracking too ambiguous or low-observability for a confident verdict",
        )
    blocking_states = [s for s in evidence.states if s in _SPEAKER_MOUTH_BLOCKING_STATES]
    if blocking_states:
        # Section 11, 17: physical wrong-mouth/multi-mouth evidence is
        # only promoted to a hard blocker with sufficient coverage --
        # the R3-qualified low-coverage safety behavior must survive
        # into the policy layer, never bypassed.
        if evidence.coverage < _LOW_COVERAGE_THRESHOLD:
            return DimensionAssessment(
                dimension="SPEAKER_MOUTH", capability=capability, status="INSUFFICIENT_EVIDENCE",
                confidence="LOW", coverage=evidence.coverage,
                reason_codes=("LOW_OBSERVABILITY",),
                note=f"physical mouth-conflict states {blocking_states} observed but coverage {evidence.coverage:.2f} is below the qualified confidence threshold",
            )
        reason_codes = tuple(_SPEAKER_MOUTH_REASON_CODE_BY_STATE[s] for s in blocking_states)
        _assert_status_allowed("SPEAKER_MOUTH", "BLOCKING")
        return DimensionAssessment(
            dimension="SPEAKER_MOUTH", capability=capability, status="BLOCKING",
            confidence="HIGH" if evidence.coverage >= 0.75 else "MEDIUM",
            coverage=evidence.coverage, reason_codes=reason_codes,
            details={"states": list(evidence.states), "conflicts": [c.model_dump(mode="json") for c in evidence.conflicts]},
            note="R3-qualified physical mouth-attribution evidence",
        )
    # LISTENER_SPEECHLIKE_MOUTH_ACTIVITY / VOICE_MOUTH_CONFLICT alone
    # (Section 11): known false-positive-like rate from R3's own
    # qualification -- warning only, never a blocker by itself.
    if "LISTENER_SPEECHLIKE_MOUTH_ACTIVITY" in evidence.states or "VOICE_MOUTH_CONFLICT" in evidence.states:
        return DimensionAssessment(
            dimension="SPEAKER_MOUTH", capability=capability, status="WARNING",
            confidence="MEDIUM", coverage=evidence.coverage,
            reason_codes=("LISTENER_MOUTH_ACTIVITY",) if "LISTENER_SPEECHLIKE_MOUTH_ACTIVITY" in evidence.states else ("VOICE_MOUTH_CONFLICT",),
            details={"states": list(evidence.states)},
            note="listener-mouth activity / voice-mouth conflict alone -- R3 found a real, non-zero false-positive-like rate for this signal; never promoted to a blocker by itself",
        )
    if "CORRECT_EXPECTED_MOUTH_ACTIVE" in evidence.states or "EXPECTED_MOUTH_NOT_ACTIVE" in evidence.states:
        return DimensionAssessment(
            dimension="SPEAKER_MOUTH", capability=capability, status="PASS",
            confidence="HIGH" if evidence.coverage >= 0.75 else "MEDIUM", coverage=evidence.coverage,
            details={"states": list(evidence.states)},
        )
    return DimensionAssessment(
        dimension="SPEAKER_MOUTH", capability=capability, status="INSUFFICIENT_EVIDENCE",
        confidence="LOW", coverage=evidence.coverage, reason_codes=("LOW_OBSERVABILITY",),
        details={"states": list(evidence.states)},
    )


# ---------------------------------------------------------------------------
# Section 12, 33-35: VISUAL_IDENTITY policy input (reuses R1's closed
# FaceTrackObservation contract).
# ---------------------------------------------------------------------------


def assess_visual_identity(
    *, expected_track: FaceTrackObservation | None, mismatch_detected: bool = False,
) -> DimensionAssessment:
    """A visual-identity BLOCKING verdict requires usable face evidence,
    sufficient coverage, AND qualified mismatch evidence (Section 12) --
    ``mismatch_detected`` is supplied by the caller from an already-
    qualified wrong-reference/competitive-assignment comparison (R1),
    never invented inside this policy layer. Low coverage or an
    AMBIGUOUS/OCCLUDED/NOT_VISIBLE track always abstains, never blocks."""
    capability = CURRENT_CAPABILITY_PROFILE.get("VISUAL_IDENTITY")
    if expected_track is None:
        return DimensionAssessment(
            dimension="VISUAL_IDENTITY", capability=capability, status="PROVIDER_DEFERRED",
            confidence="UNKNOWN", note="face-identity evidence not supplied",
        )
    if expected_track.identity_state in ("NOT_VISIBLE", "TRACK_LOST"):
        return DimensionAssessment(
            dimension="VISUAL_IDENTITY", capability=capability, status="INSUFFICIENT_EVIDENCE",
            confidence="LOW", coverage=expected_track.coverage_ratio, reason_codes=("LOW_OBSERVABILITY",),
            note="expected character not visible/tracked -- absence is not evaluated as a defect by this dimension",
        )
    if expected_track.coverage_ratio < _LOW_COVERAGE_THRESHOLD:
        return DimensionAssessment(
            dimension="VISUAL_IDENTITY", capability=capability, status="INSUFFICIENT_EVIDENCE",
            confidence="LOW", coverage=expected_track.coverage_ratio, reason_codes=("LOW_OBSERVABILITY",),
            note=f"coverage {expected_track.coverage_ratio:.2f} below the qualified confidence threshold",
        )
    if mismatch_detected:
        if expected_track.identity_state == "IDENTIFIED":
            # A confidently-identified-as-expected track cannot
            # simultaneously be a qualified mismatch -- an inconsistent
            # caller input, treated conservatively as insufficient
            # rather than either extreme.
            return DimensionAssessment(
                dimension="VISUAL_IDENTITY", capability=capability, status="INSUFFICIENT_EVIDENCE",
                confidence="LOW", coverage=expected_track.coverage_ratio, reason_codes=("PROVIDER_CONFLICT",),
                note="mismatch_detected=True conflicts with an IDENTIFIED track for the same character -- abstaining",
            )
        _assert_status_allowed("VISUAL_IDENTITY", "BLOCKING")
        return DimensionAssessment(
            dimension="VISUAL_IDENTITY", capability=capability, status="BLOCKING",
            confidence="HIGH" if expected_track.coverage_ratio >= 0.75 else "MEDIUM",
            coverage=expected_track.coverage_ratio, reason_codes=("IDENTITY_MISMATCH",),
            details={"identity_state": expected_track.identity_state, "median_similarity": expected_track.median_similarity},
            note="qualified reference-competition mismatch evidence with sufficient coverage",
        )
    if expected_track.identity_state == "IDENTIFIED":
        return DimensionAssessment(
            dimension="VISUAL_IDENTITY", capability=capability, status="PASS",
            confidence="HIGH" if expected_track.coverage_ratio >= 0.75 else "MEDIUM",
            coverage=expected_track.coverage_ratio,
        )
    # AMBIGUOUS / OCCLUDED / TOO_SMALL -- never a mismatch by itself.
    return DimensionAssessment(
        dimension="VISUAL_IDENTITY", capability=capability, status="INSUFFICIENT_EVIDENCE",
        confidence="LOW", coverage=expected_track.coverage_ratio, reason_codes=("LOW_OBSERVABILITY",),
        details={"identity_state": expected_track.identity_state},
    )


# ---------------------------------------------------------------------------
# Section 13, 33-35: VOICE_IDENTITY policy input -- DIAGNOSTIC_ONLY,
# frozen conclusion, never a blocker.
# ---------------------------------------------------------------------------


def assess_voice_identity(competition: VoiceReferenceCompetitionResult | None) -> DimensionAssessment:
    """R2's frozen conclusion enforced structurally: this function has NO
    code path that returns ``BLOCKING`` -- the dimension is permanently
    excluded from ``HARD_BLOCKER_ELIGIBLE_DIMENSIONS`` and this function
    never even attempts it, regardless of how wrong the diagnostic
    result looks."""
    capability = CURRENT_CAPABILITY_PROFILE.get("VOICE_IDENTITY")
    if competition is None:
        return DimensionAssessment(
            dimension="VOICE_IDENTITY", capability=capability, status="PROVIDER_DEFERRED",
            confidence="UNKNOWN", note="voice reference-competition evidence not supplied",
        )
    if competition.reliability_state in ("NO_VALID_AUDIO", "INSUFFICIENT_EVIDENCE", "LOW_DURATION", "MULTI_SPEAKER_UNSEGMENTED"):
        return DimensionAssessment(
            dimension="VOICE_IDENTITY", capability=capability, status="INSUFFICIENT_EVIDENCE",
            confidence="LOW", reason_codes=("LOW_OBSERVABILITY",),
            details={"reliability_state": competition.reliability_state},
            note="H3 short-turn SpeechBrain identity is DIAGNOSTIC_ONLY and this segment does not meet even the observed reliable-duration/clarity region",
        )
    agrees = competition.best_match_speaker_key == competition.expected_speaker_key
    return DimensionAssessment(
        dimension="VOICE_IDENTITY", capability=capability,
        status="WARNING" if not agrees else "PASS",
        confidence="LOW",  # NEVER HIGH -- diagnostic-only, per R2.
        reason_codes=() if agrees else ("VOICE_DIAGNOSTIC_DISAGREEMENT",),
        details={
            "best_match_speaker_key": competition.best_match_speaker_key,
            "expected_speaker_key": competition.expected_speaker_key,
            "margin": competition.margin,
        },
        note="DIAGNOSTIC_ONLY (R2): supporting context only, never a hard production decision, never promoted to BLOCKING",
    )


# ---------------------------------------------------------------------------
# Section 14, 33-35: TEMPORAL_CONTINUITY policy input (reuses L2.6C's
# closed TemporalContinuityEvidence contract).
# ---------------------------------------------------------------------------

_CONTINUITY_LINEAGE_BLOCKING_FINDINGS = frozenset({
    "REJECTED_PREDECESSOR_DETECTED", "FAILED_PREDECESSOR_DETECTED", "PREDECESSOR_CLIP_MISSING", "PREDECESSOR_CANDIDATE_MISSING",
})


def assess_temporal_continuity(
    evidence: TemporalContinuityEvidence | None, *, lineage_finding: str | None = None,
) -> DimensionAssessment:
    """RAFT/appearance-jump proxies remain diagnostic (Section 14) --
    this function has no code path that promotes ``LARGE_DISCONTINUITY_
    PROXY``/``LARGE_APPEARANCE_JUMP_PROXY`` alone to BLOCKING. The ONLY
    qualified BLOCKING path is an unambiguous continuation-source
    invariant violation (``lineage_finding``, sourced from the
    already-existing, already-qualified
    ``qc_evidence.py::evaluate_temporal_continuity_evidence`` -- this
    function never re-derives lineage validity itself)."""
    capability = CURRENT_CAPABILITY_PROFILE.get("TEMPORAL_CONTINUITY")
    if lineage_finding in _CONTINUITY_LINEAGE_BLOCKING_FINDINGS:
        _assert_status_allowed("TEMPORAL_CONTINUITY", "BLOCKING")
        return DimensionAssessment(
            dimension="TEMPORAL_CONTINUITY", capability=capability, status="BLOCKING",
            confidence="HIGH", reason_codes=("CONTINUATION_SOURCE_INVARIANT_VIOLATION",),
            details={"lineage_finding": lineage_finding},
            note="domain.invariants-qualified continuation-source violation, not a low-level proxy",
        )
    if evidence is None:
        return DimensionAssessment(
            dimension="TEMPORAL_CONTINUITY", capability=capability, status="PROVIDER_DEFERRED",
            confidence="UNKNOWN", note="temporal continuity evidence not supplied",
        )
    if evidence.observability == "NOT_APPLICABLE":
        return DimensionAssessment(
            dimension="TEMPORAL_CONTINUITY", capability=capability, status="NOT_APPLICABLE",
            confidence="HIGH", note=evidence.note,
        )
    if evidence.observability == "INSUFFICIENT_EVIDENCE":
        return DimensionAssessment(
            dimension="TEMPORAL_CONTINUITY", capability=capability, status="INSUFFICIENT_EVIDENCE",
            confidence="LOW", reason_codes=("LOW_OBSERVABILITY",),
        )
    warning_reasons: list[str] = []
    if evidence.motion is not None and evidence.motion.state == "LARGE_DISCONTINUITY_PROXY":
        warning_reasons.append("CONTINUITY_MOTION_PROXY_WARNING")
    if evidence.appearance is not None and evidence.appearance.state == "LARGE_APPEARANCE_JUMP_PROXY":
        warning_reasons.append("CONTINUITY_APPEARANCE_PROXY_WARNING")
    if evidence.identity is not None and evidence.identity.overall_state == "CHARACTER_DISAPPEARED":
        warning_reasons.append("CONTINUITY_CHARACTER_DISAPPEARED")
    if warning_reasons:
        return DimensionAssessment(
            dimension="TEMPORAL_CONTINUITY", capability=capability, status="WARNING",
            confidence="MEDIUM" if evidence.observability == "SUFFICIENT" else "LOW",
            reason_codes=tuple(warning_reasons),
            details={"conflicts": [c.model_dump(mode="json") for c in evidence.conflicts]},
            note="diagnostic-only proxy warning(s); never promoted to a blocker by themselves",
        )
    return DimensionAssessment(
        dimension="TEMPORAL_CONTINUITY", capability=capability, status="PASS",
        confidence="HIGH" if evidence.observability == "SUFFICIENT" else "MEDIUM",
    )


# ---------------------------------------------------------------------------
# Section 15-16, 33-35: SEMANTIC_VISUAL / NARRATIVE -- always deferred in
# the current profile, never PASS/BLOCKING.
# ---------------------------------------------------------------------------


def assess_semantic_visual(evidence: VisualQualityEvidence | None) -> DimensionAssessment:
    capability = CURRENT_CAPABILITY_PROFILE.get("SEMANTIC_VISUAL")
    if capability != "AVAILABLE":
        # Section 15: an ungrounded/deferred VLM result must NEVER
        # become PASS or BLOCKING, regardless of what it contains.
        return DimensionAssessment(
            dimension="SEMANTIC_VISUAL", capability=capability, status="PROVIDER_DEFERRED",
            confidence="UNKNOWN", reason_codes=("SEMANTIC_VISUAL_DEFERRED",),
            details={"grounding_state": evidence.grounding_state if evidence is not None else None},
            note="semantic visual QC is deferred pending a qualified grounded provider (see qc_semantic_evidence.py's requalification contract)",
        )
    # Only reachable under a FUTURE (simulated) capability profile.
    if evidence is None or evidence.capability_status != "AVAILABLE":
        return DimensionAssessment(
            dimension="SEMANTIC_VISUAL", capability=capability, status="INSUFFICIENT_EVIDENCE",
            confidence="LOW", reason_codes=("LOW_OBSERVABILITY",),
        )
    return DimensionAssessment(dimension="SEMANTIC_VISUAL", capability=capability, status="PASS", confidence="MEDIUM")


def assess_narrative(capability_override: CapabilityState | None = None) -> DimensionAssessment:
    capability = capability_override or CURRENT_CAPABILITY_PROFILE.get("NARRATIVE")
    if capability != "AVAILABLE":
        return DimensionAssessment(
            dimension="NARRATIVE", capability=capability, status="PROVIDER_DEFERRED",
            confidence="UNKNOWN", reason_codes=("NARRATIVE_DEFERRED",),
            note="narrative QC is deferred/unqualified -- never used as a hard production decision",
        )
    return DimensionAssessment(dimension="NARRATIVE", capability=capability, status="INSUFFICIENT_EVIDENCE", confidence="LOW")


# ---------------------------------------------------------------------------
# Section 9, generic reuse for TECHNICAL_MEDIA / DIALOGUE_ALIGNMENT --
# these already produce a QCEvidenceItem-shaped status
# (PASS/WARNING/BLOCKING/UNAVAILABLE/NOT_RUN/ERROR/INSUFFICIENT_EVIDENCE)
# via qc_evidence.py; this maps that EXISTING vocabulary into the policy
# vocabulary rather than re-deriving a verdict from raw scores.
# ---------------------------------------------------------------------------

_QC_EVIDENCE_STATUS_TO_POLICY: dict[str, DimensionAssessmentStatus] = {
    "PASS": "PASS",
    "WARNING": "WARNING",
    "BLOCKING": "BLOCKING",
    "UNAVAILABLE": "PROVIDER_ERROR",
    "ERROR": "PROVIDER_ERROR",
    "NOT_RUN": "PROVIDER_DEFERRED",
    "INSUFFICIENT_EVIDENCE": "INSUFFICIENT_EVIDENCE",
}


def assess_from_qc_evidence_status(
    dimension: QCPolicyDimension, *, qc_status: str | None, coverage: float | None = None, details: dict[str, Any] | None = None,
) -> DimensionAssessment:
    capability = CURRENT_CAPABILITY_PROFILE.get(dimension)
    if qc_status is None:
        return DimensionAssessment(dimension=dimension, capability=capability, status="PROVIDER_DEFERRED", confidence="UNKNOWN")
    status = _QC_EVIDENCE_STATUS_TO_POLICY.get(qc_status, "INSUFFICIENT_EVIDENCE")
    reason_codes: tuple[str, ...] = ()
    if status == "BLOCKING":
        if dimension not in HARD_BLOCKER_ELIGIBLE_DIMENSIONS:
            status = "WARNING"  # structural downgrade -- never silently drop the signal, never block from a non-eligible dimension
        else:
            reason_codes = (f"{dimension}_BLOCKING",) if dimension != "TECHNICAL_MEDIA" else ("TECHNICAL_MEDIA_CORRUPT",)
    confidence: Literal["HIGH", "MEDIUM", "LOW", "UNKNOWN"] = "UNKNOWN"
    if status in ("PASS", "BLOCKING"):
        confidence = "HIGH" if (coverage is None or coverage >= 0.75) else "MEDIUM"
    elif status == "WARNING":
        confidence = "MEDIUM"
    elif status == "INSUFFICIENT_EVIDENCE":
        confidence = "LOW"
    return DimensionAssessment(
        dimension=dimension, capability=capability, status=status, confidence=confidence,
        coverage=coverage, reason_codes=reason_codes, details=details or {},
    )


# ---------------------------------------------------------------------------
# Section 19-20, 27: cross-dimension conflicts + the shadow decision itself.
# ---------------------------------------------------------------------------


class ShadowConflict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    description: str
    dimension_a: QCPolicyDimension
    conclusion_a: str
    dimension_b: QCPolicyDimension
    conclusion_b: str


def detect_cross_dimension_conflicts(assessments: tuple[DimensionAssessment, ...]) -> tuple[ShadowConflict, ...]:
    by_dim = {a.dimension: a for a in assessments}
    conflicts: list[ShadowConflict] = []
    voice, mouth = by_dim.get("VOICE_IDENTITY"), by_dim.get("SPEAKER_MOUTH")
    if voice is not None and mouth is not None and voice.status == "WARNING" and mouth.status == "PASS":
        conflicts.append(ShadowConflict(
            description="voice diagnostic disagrees with the expected speaker while physical mouth evidence supports it",
            dimension_a="VOICE_IDENTITY", conclusion_a="diagnostic disagreement",
            dimension_b="SPEAKER_MOUTH", conclusion_b="PASS",
        ))
    identity, continuity = by_dim.get("VISUAL_IDENTITY"), by_dim.get("TEMPORAL_CONTINUITY")
    if identity is not None and continuity is not None and identity.status == "PASS" and continuity.status == "WARNING":
        conflicts.append(ShadowConflict(
            description="visual identity is confidently preserved while temporal continuity reports a diagnostic warning",
            dimension_a="VISUAL_IDENTITY", conclusion_a="PASS",
            dimension_b="TEMPORAL_CONTINUITY", conclusion_b="WARNING",
        ))
    return tuple(conflicts)


ShadowRecommendation = Literal[
    "SHADOW_PASS_ELIGIBLE", "SHADOW_DEFECT_DETECTED", "SHADOW_HUMAN_REVIEW_REQUIRED",
    "SHADOW_PROVIDER_FAILURE", "SHADOW_INSUFFICIENT_EVIDENCE",
]


class ShadowQCDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str
    policy_id: str
    policy_version: str
    capability_profile_version: str
    evidence_fingerprint: str
    created_at: str

    dimensions: tuple[DimensionAssessment, ...]
    hard_blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    insufficient_dimensions: tuple[QCPolicyDimension, ...]
    deferred_dimensions: tuple[QCPolicyDimension, ...]
    provider_errors: tuple[QCPolicyDimension, ...]
    conflicts: tuple[ShadowConflict, ...]

    overall_shadow_recommendation: ShadowRecommendation
    autonomous_eligible: bool
    human_review_required: bool
    rationale_codes: tuple[str, ...]


def compute_shadow_evidence_fingerprint(
    *, candidate_artifact_fingerprint: str | None, previous_canonical_fingerprint: str | None,
    dimension_fingerprints: dict[str, str | None], policy_version: str, capability_profile_version: str,
) -> str:
    """Section 27: identifies exactly which evidence a decision used, so
    a stale decision (built against an older Candidate/predecessor
    artifact, an older provider version, or an older policy) is
    trivially distinguishable from a current one -- pure function of its
    inputs, deterministic (Section 29)."""
    payload = {
        "candidate_artifact_fingerprint": candidate_artifact_fingerprint,
        "previous_canonical_fingerprint": previous_canonical_fingerprint,
        "dimension_fingerprints": dict(sorted(dimension_fingerprints.items())),
        "policy_version": policy_version,
        "capability_profile_version": capability_profile_version,
    }
    stable = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()


def build_shadow_qc_decision(
    *,
    candidate_id: str,
    dimensions: tuple[DimensionAssessment, ...],
    evidence_fingerprint: str,
    capability_profile: CapabilityProfile = CURRENT_CAPABILITY_PROFILE,
    conflicts: tuple[ShadowConflict, ...] | None = None,
) -> ShadowQCDecision:
    """Section 20-24, 29: the ONE assembly point. Pure function of its
    inputs -- ``SHADOW_DECISION_IDEMPOTENT = TRUE`` (recomputing against
    identical ``dimensions``/``evidence_fingerprint`` always yields an
    identical semantic result, ``created_at`` aside)."""
    resolved_conflicts = conflicts if conflicts is not None else detect_cross_dimension_conflicts(dimensions)

    hard_blockers = tuple(code for a in dimensions if a.status == "BLOCKING" for code in a.reason_codes)
    warnings = tuple(code for a in dimensions if a.status == "WARNING" for code in (a.reason_codes or (f"{a.dimension}_WARNING",)))
    insufficient_dimensions = tuple(a.dimension for a in dimensions if a.status == "INSUFFICIENT_EVIDENCE")
    deferred_dimensions = tuple(a.dimension for a in dimensions if a.status == "PROVIDER_DEFERRED")
    provider_errors = tuple(a.dimension for a in dimensions if a.status == "PROVIDER_ERROR")

    # Section 21, 24: strict precedence -- a real defect always wins over
    # a provider error, which always wins over mere insufficiency, which
    # always wins over an unresolved conflict, which always wins over a
    # clean pass. A provider crash is NEVER promoted to a Candidate
    # defect unless an INDEPENDENT qualified dimension already produced one.
    if hard_blockers:
        overall: ShadowRecommendation = "SHADOW_DEFECT_DETECTED"
    elif provider_errors:
        overall = "SHADOW_PROVIDER_FAILURE"
    elif insufficient_dimensions:
        overall = "SHADOW_INSUFFICIENT_EVIDENCE"
    elif resolved_conflicts:
        overall = "SHADOW_HUMAN_REVIEW_REQUIRED"
    else:
        overall = "SHADOW_PASS_ELIGIBLE"

    # Section 16, 22, 36: autonomous eligibility requires BOTH a clean
    # shadow outcome AND every dimension actually being AVAILABLE (never
    # DIAGNOSTIC_ONLY/PROVIDER_DEFERRED) -- under the CURRENT profile
    # SEMANTIC_VISUAL/NARRATIVE are always deferred, so this is always
    # False today; the check itself is capability-driven so a genuinely
    # future, fully-qualified profile could flip it without any code change.
    all_dimensions_available = all(capability_profile.get(d) == "AVAILABLE" for d in ALL_POLICY_DIMENSIONS)
    autonomous_eligible = overall == "SHADOW_PASS_ELIGIBLE" and all_dimensions_available

    # Section 23: human review is required whenever the outcome is not a
    # clean, fully-available pass -- which, given the current profile,
    # is always (VOICE_IDENTITY is diagnostic-only and SEMANTIC_VISUAL/
    # NARRATIVE are deferred, so `all_dimensions_available` is always False).
    human_review_required = not autonomous_eligible

    rationale_codes: list[str] = list(hard_blockers) + list(warnings)
    if "SEMANTIC_VISUAL" in deferred_dimensions:
        rationale_codes.append("SEMANTIC_VISUAL_DEFERRED")
    if "NARRATIVE" in deferred_dimensions:
        rationale_codes.append("NARRATIVE_DEFERRED")
    if provider_errors:
        rationale_codes.append("PROVIDER_ERROR")
    if not all_dimensions_available:
        rationale_codes.append("HUMAN_REVIEW_REQUIRED_DEFERRED_CAPABILITY")

    return ShadowQCDecision(
        candidate_id=candidate_id, policy_id=SHADOW_POLICY_ID, policy_version=SHADOW_POLICY_VERSION,
        capability_profile_version=capability_profile.profile_version, evidence_fingerprint=evidence_fingerprint,
        created_at=datetime.now(UTC).isoformat(),
        dimensions=dimensions, hard_blockers=hard_blockers, warnings=warnings,
        insufficient_dimensions=insufficient_dimensions, deferred_dimensions=deferred_dimensions,
        provider_errors=provider_errors, conflicts=resolved_conflicts,
        overall_shadow_recommendation=overall, autonomous_eligible=autonomous_eligible,
        human_review_required=human_review_required, rationale_codes=tuple(dict.fromkeys(rationale_codes)),
    )
