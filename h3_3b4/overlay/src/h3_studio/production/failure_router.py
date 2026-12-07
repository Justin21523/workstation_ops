"""F9 Section 12 — deterministic ProductionFailureCode -> recovery routing.

Generalizes the pattern already proven for silent speech
(``audio_policy.SilentRetryState``) to every ``ProductionFailureCode``.
Bounded, configurable retry counts per class; the selected strategy and the
attempt count are always returned so the caller can persist "why this
strategy was chosen" instead of the caller re-deriving it.

This module does not itself execute a retry — it is a pure decision
function consumed by ``autopilot.decide_candidate`` and the manual
retry/resume path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from h3_studio.domain.enums import (
    FailureDomain,
    FailureOrigin,
    FailureOriginBasis,
    ProductionFailureCode,
    RetryAction,
)

# Actions beyond the existing RetryAction vocabulary — these route to a
# different subsystem (dialogue planning, hard block) rather than a
# render-retry action.
ACTION_DIALOGUE_FIT_REPAIR = "DIALOGUE_FIT_REPAIR"
ACTION_CONTINUATION_SPLIT = "CONTINUATION_SPLIT"
ACTION_BLOCK_SYSTEM = "BLOCK_SYSTEM"
ACTION_HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"

# Default bounded retry budget per failure class. A class not listed here
# gets DEFAULT_MAX_ATTEMPTS. Never unbounded.
DEFAULT_MAX_ATTEMPTS = 2
_MAX_ATTEMPTS_BY_CODE: dict[ProductionFailureCode, int] = {
    ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED: 2,  # matches SilentRetryState
    ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET: 2,  # one fit repair, then one split
    ProductionFailureCode.DIALOGUE_TRUNCATED: 2,
    ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED: 2,
    ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE: 2,
    ProductionFailureCode.TEMPORAL_DRIFT: 2,
    ProductionFailureCode.VISUAL_CONTINUITY_WARNING: 2,
    ProductionFailureCode.POST_RENDER_QC_FAILED: 1,
    # Reference/canonical failures are never a render-quality problem —
    # zero automated retries, always a hard block.
    ProductionFailureCode.REFERENCE_AUTHORITY_FAILED: 0,
    ProductionFailureCode.VOICE_AUTHORITY_FAILED: 0,
    ProductionFailureCode.CANONICAL_SOURCE_MISMATCH: 0,
    # The deterministic double-check already happened inside
    # build_candidate_generation_request before this code is ever raised;
    # a router-level retry is just "call auto_prepare_next_candidate again"
    # with the same already-validated ClipSpec, bounded to 1.
    ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED: 1,
    # SYSTEM_BLOCKED classes — never auto-retried.
    ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED: 0,
    ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION: 0,
    ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED: 0,
}

# F14-E reporting taxonomy. Keep this mapping explicit and exhaustive so a
# newly added ProductionFailureCode cannot silently disappear from rollups.
# This does not express routing or evaluator confidence. In particular,
# COMFYUI_SUBMIT_FAILED and RENDER_FAILED retain the approved F14-A
# attribution to the model/execution adherence bucket for reporting.
_FAILURE_DOMAIN_BY_CODE: dict[ProductionFailureCode, FailureDomain] = {
    ProductionFailureCode.REFERENCE_AUTHORITY_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.VOICE_AUTHORITY_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.CANONICAL_SOURCE_MISMATCH: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.LLM_QUALITY_GATE_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.LLM_START_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.LLM_SCHEMA_INVALID: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.RESOURCE_TRANSITION_FAILED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED: FailureDomain.SOFTWARE_PLANNING_FAILURE,
    ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.DIALOGUE_TRUNCATED: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.TEMPORAL_DRIFT: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.VISUAL_CONTINUITY_WARNING: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.POST_RENDER_QC_FAILED: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.COMFYUI_SUBMIT_FAILED: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
    ProductionFailureCode.RENDER_FAILED: FailureDomain.H3_MODEL_ADHERENCE_FAILURE,
}


def failure_domain_for_code(
    failure_code: str | ProductionFailureCode,
) -> FailureDomain | None:
    """Return the exhaustive reporting domain, or ``None`` for unknown codes."""
    try:
        code = ProductionFailureCode(failure_code)
    except ValueError:
        return None
    return _FAILURE_DOMAIN_BY_CODE.get(code)


def failure_domain_mapping() -> dict[str, str]:
    """Return the stable public mapping used by reports and soak tooling."""
    return {code.value: domain.value for code, domain in _FAILURE_DOMAIN_BY_CODE.items()}


def _validate_failure_domain_mapping() -> None:
    current_codes = set(ProductionFailureCode)
    mapped_codes = set(_FAILURE_DOMAIN_BY_CODE)
    if current_codes != mapped_codes:
        missing = sorted(code.value for code in current_codes - mapped_codes)
        extra = sorted(code.value for code in mapped_codes - current_codes)
        raise RuntimeError(
            "ProductionFailureCode taxonomy is not exhaustive: "
            f"missing={missing}, extra={extra}"
        )


_validate_failure_domain_mapping()

# LF2-R4T-F14-Q4: a second, more precise, orthogonal attribution axis on
# top of _FAILURE_DOMAIN_BY_CODE above (which is preserved unchanged for
# backward compatibility). This is the BASE mapping -- conservative for
# the two genuinely context-sensitive codes (DIALOGUE_REPLAN_REQUIRED,
# POST_RENDER_QC_FAILED); see resolve_failure_origin() below for the
# structured-evidence refinement of those two. Every other code's
# resolved origin always equals its base origin.
#
# DIALOGUE_DURATION_OVER_BUDGET is PLANNING_MODEL_OUTPUT here even though
# legacy FailureDomain reports it as SOFTWARE_PLANNING_FAILURE -- the model
# wrote overly long dialogue; the backend deterministically detected it,
# but the root cause is model content, not a backend defect. This is
# exactly the precision gap this axis exists to close; the legacy field is
# never changed.
_BASE_FAILURE_ORIGIN_BY_CODE: dict[ProductionFailureCode, FailureOrigin] = {
    ProductionFailureCode.REFERENCE_AUTHORITY_FAILED: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.VOICE_AUTHORITY_FAILED: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.CANONICAL_SOURCE_MISMATCH: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED: FailureOrigin.PLANNING_SOFTWARE,
    # Context-sensitive (base only) -- see resolve_failure_origin().
    ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED: FailureOrigin.PLANNING_SOFTWARE,
    ProductionFailureCode.LLM_QUALITY_GATE_FAILED: FailureOrigin.PLANNING_MODEL_OUTPUT,
    ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET: FailureOrigin.PLANNING_MODEL_OUTPUT,
    ProductionFailureCode.LLM_SCHEMA_INVALID: FailureOrigin.PLANNING_MODEL_OUTPUT,
    ProductionFailureCode.LLM_START_FAILED: FailureOrigin.EXECUTION_INFRASTRUCTURE,
    ProductionFailureCode.RESOURCE_TRANSITION_FAILED: FailureOrigin.EXECUTION_INFRASTRUCTURE,
    ProductionFailureCode.COMFYUI_SUBMIT_FAILED: FailureOrigin.EXECUTION_INFRASTRUCTURE,
    ProductionFailureCode.RENDER_FAILED: FailureOrigin.EXECUTION_INFRASTRUCTURE,
    ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED: FailureOrigin.H3_MODEL_ADHERENCE,
    ProductionFailureCode.DIALOGUE_TRUNCATED: FailureOrigin.H3_MODEL_ADHERENCE,
    ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED: FailureOrigin.H3_MODEL_ADHERENCE,
    ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE: FailureOrigin.H3_MODEL_ADHERENCE,
    ProductionFailureCode.TEMPORAL_DRIFT: FailureOrigin.H3_MODEL_ADHERENCE,
    ProductionFailureCode.VISUAL_CONTINUITY_WARNING: FailureOrigin.H3_MODEL_ADHERENCE,
    # Context-sensitive (base only) -- see resolve_failure_origin().
    ProductionFailureCode.POST_RENDER_QC_FAILED: FailureOrigin.H3_MODEL_ADHERENCE,
}

# The only two codes whose resolved origin can differ from their base
# origin, given real structured evidence. Documented explicitly rather
# than left implicit.
CONTEXT_SENSITIVE_FAILURE_CODES: frozenset[ProductionFailureCode] = frozenset(
    {
        ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED,
        ProductionFailureCode.POST_RENDER_QC_FAILED,
    }
)

# Real per-component QC codes (qc_policy.py's QCComponentResult.code) that
# indicate the render artifact itself was invalid/incomplete -- an
# evaluator/infrastructure-adjacent condition, never "H3 authored the
# wrong content."
_POST_RENDER_INFRASTRUCTURE_COMPONENT_CODES = frozenset({"MEDIA_CORRUPT", "RENDER_INCOMPLETE"})
# Real per-component QC codes that represent genuine content-adherence
# verdicts.
_POST_RENDER_ADHERENCE_COMPONENT_CODES = frozenset(
    {
        "SPEECH_ADHERENCE_FAILED",
        "DIALOGUE_ADHERENCE_FAILED",
        "WRONG_SPEAKER",
        "SEVERE_TEMPORAL_DRIFT",
        "SEVERE_CONTINUITY_BREAK",
        "MAJOR_DIALOGUE_MISMATCH",
    }
)

# LF2-R4T-F14-Q4: real emitted failure strings confirmed by direct audit to
# be genuinely equivalent to a canonical ProductionFailureCode (never
# name-guessed) -- see the Q4 acceptance report for the exact evidence
# checked for each. Raw values are NEVER lost (see normalize_raw_failure_code);
# this registry only supplies the canonical equivalent when one exists.
_KNOWN_RUNTIME_ALIASES: dict[str, ProductionFailureCode] = {
    # candidate_generation.py:1421-1427 -- real JobState.FAILED render
    # process/job failure. Same real condition RENDER_FAILED exists to
    # represent.
    "COMFYUI_RENDER_FAILED": ProductionFailureCode.RENDER_FAILED,
    # candidate_generation.py:1123,1140 -- the ComfyUI submission layer
    # failed to accept/confirm the job before execution began. Same real
    # condition COMFYUI_SUBMIT_FAILED exists to represent.
    "SUBMISSION_REJECTED": ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
    "SUBMISSION_UNCERTAIN": ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
    # quality_contracts.py:234 (speech_adherence_result) -- a REAL_MODEL
    # Whisper-transcript-vs-expected-text comparison. This is the exact
    # evaluator H3_SPEECH_ADHERENCE_FAILURE's name and component
    # (_EVALUATOR_TYPE_BY_COMPONENT["speech_adherence"]) already describe;
    # DIALOGUE_ADHERENCE_FAILED was NOT chosen -- no evidence ties that
    # code to this specific Whisper-based evaluator function.
    "SPEECH_ADHERENCE_FAILED": ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE,
    # post_render_quality.py:246 (temporal_drift_quality) -- a DETERMINISTIC
    # frame-to-frame luminance-delta check, the exact "temporal" component
    # TEMPORAL_DRIFT already represents.
    "TEMPORAL_VISUAL_DRIFT_SUSPECTED": ProductionFailureCode.TEMPORAL_DRIFT,
}


def base_failure_origin_for_code(
    failure_code: str | ProductionFailureCode,
) -> FailureOrigin | None:
    """Return the exhaustive BASE origin, or ``None`` for an unknown code.
    Conservative for the two context-sensitive codes -- see
    ``resolve_failure_origin`` for structured-evidence refinement."""
    try:
        code = ProductionFailureCode(failure_code)
    except ValueError:
        return None
    return _BASE_FAILURE_ORIGIN_BY_CODE.get(code)


def _validate_failure_origin_mapping() -> None:
    current_codes = set(ProductionFailureCode)
    mapped_codes = set(_BASE_FAILURE_ORIGIN_BY_CODE)
    if current_codes != mapped_codes:
        missing = sorted(code.value for code in current_codes - mapped_codes)
        extra = sorted(code.value for code in mapped_codes - current_codes)
        raise RuntimeError(
            "ProductionFailureCode taxonomy is not exhaustive for FailureOrigin: "
            f"missing={missing}, extra={extra}"
        )


_validate_failure_origin_mapping()


def resolve_failure_origin(
    failure_code: str | ProductionFailureCode,
    *,
    raw_message: str | None = None,
    component_evidence: dict[str, Any] | None = None,
) -> tuple[FailureOrigin | None, FailureOriginBasis]:
    """Refine the base FailureOrigin using ONLY exact, already-known
    structured substrings/component codes -- never free text, never an
    LLM. For every code outside ``CONTEXT_SENSITIVE_FAILURE_CODES``, the
    resolved origin always equals the base origin. Unresolvable/ambiguous
    evidence falls back to the base mapping, never a guess."""
    try:
        code = ProductionFailureCode(failure_code)
    except ValueError:
        return None, FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING

    if code is ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED:
        message = raw_message or ""
        if "EPISODE_RUNTIME_INFEASIBLE" in message:
            return FailureOrigin.PRODUCTION_CONSTRAINT, FailureOriginBasis.STRUCTURED_FAILURE_SUBREASON
        if "Clip has no Beat authority" in message:
            return FailureOrigin.PLANNING_SOFTWARE, FailureOriginBasis.STRUCTURED_FAILURE_SUBREASON
        return (
            _BASE_FAILURE_ORIGIN_BY_CODE[code],
            FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING,
        )

    if code is ProductionFailureCode.POST_RENDER_QC_FAILED:
        component_codes = {
            str(component.get("code") or "").upper()
            for component in (component_evidence or {}).values()
            if isinstance(component, dict)
        }
        if component_codes & _POST_RENDER_INFRASTRUCTURE_COMPONENT_CODES:
            return (
                FailureOrigin.EXECUTION_INFRASTRUCTURE,
                FailureOriginBasis.POST_RENDER_DETERMINISTIC_CHECK,
            )
        if component_codes & _POST_RENDER_ADHERENCE_COMPONENT_CODES:
            return (
                FailureOrigin.H3_MODEL_ADHERENCE,
                FailureOriginBasis.POST_RENDER_DETERMINISTIC_CHECK,
            )
        return (
            _BASE_FAILURE_ORIGIN_BY_CODE[code],
            FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING,
        )

    return _BASE_FAILURE_ORIGIN_BY_CODE.get(code), FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING


@dataclass(frozen=True, slots=True)
class RawFailureObservation:
    """LF2-R4T-F14-Q4: the raw/normalized failure-string boundary. The raw
    value observed at the actual emission site is NEVER overwritten or
    discarded -- normalization happens only when evidence is being
    read/built, never at the raise site itself."""

    raw_failure_code: str
    normalized_failure_code: ProductionFailureCode | None
    normalization_basis: FailureOriginBasis | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_failure_code": self.raw_failure_code,
            "normalized_failure_code": (
                self.normalized_failure_code.value if self.normalized_failure_code else None
            ),
            "normalization_basis": (
                self.normalization_basis.value if self.normalization_basis else None
            ),
        }


def normalize_raw_failure_code(raw_failure_code: str) -> RawFailureObservation:
    """Resolve a raw, actually-observed failure string to its canonical
    ``ProductionFailureCode`` equivalent, when a deterministic, audited
    equivalence exists. An unknown raw string stays unresolved
    (``normalized_failure_code=None``) -- never nearest-matched, never
    guessed. Fail-closed routing behavior for unmapped codes is unchanged;
    this boundary sits entirely in the evidence layer, upstream of and
    separate from ``route_failure``."""
    try:
        code = ProductionFailureCode(raw_failure_code)
    except ValueError:
        code = None
    if code is not None:
        return RawFailureObservation(raw_failure_code, code, FailureOriginBasis.DETERMINISTIC_FAILURE_CODE_MAPPING)
    alias = _KNOWN_RUNTIME_ALIASES.get(raw_failure_code)
    if alias is not None:
        return RawFailureObservation(raw_failure_code, alias, FailureOriginBasis.DETERMINISTIC_RUNTIME_ALIAS_MAPPING)
    return RawFailureObservation(raw_failure_code, None, None)


@dataclass(frozen=True, slots=True)
class FailureRoutingDecision:
    failure_code: str
    action: str  # a RetryAction value, or one of the ACTION_* strings above
    reason: str
    attempt: int
    max_attempts: int
    blocking: bool
    retry_action: RetryAction | None = None
    codes: tuple[str, ...] = field(default_factory=tuple)
    failure_domain: FailureDomain | None = None
    # LF2-R4T-F14-Q4: additive -- the base FailureOrigin for this decision's
    # failure_code, auto-derived exactly like failure_domain is above. This
    # is evidence only: adding it never changes action/reason/retry_action/
    # blocking/attempt/max_attempts, which are computed identically to
    # before this field existed.
    failure_origin: FailureOrigin | None = None

    def __post_init__(self) -> None:
        # Derive from the canonical code so every existing route branch gets
        # the same classification without changing routing behavior.
        if self.failure_domain is None:
            object.__setattr__(
                self,
                "failure_domain",
                failure_domain_for_code(self.failure_code),
            )
        if self.failure_origin is None:
            object.__setattr__(
                self,
                "failure_origin",
                base_failure_origin_for_code(self.failure_code),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "failure_code": self.failure_code,
            "action": self.action,
            "reason": self.reason,
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
            "blocking": self.blocking,
            "retry_action": self.retry_action.value if self.retry_action else None,
            "codes": list(self.codes),
            "failure_domain": self.failure_domain.value if self.failure_domain else None,
            "failure_origin": self.failure_origin.value if self.failure_origin else None,
        }


def route_failure(
    failure_code: str,
    *,
    prior_attempts: int = 0,
    speaker_fix_eligible: bool = False,
    already_used_speaker_fix: bool = False,
) -> FailureRoutingDecision:
    """Deterministic routing table, Section 12.

    ``prior_attempts`` counts prior REJECTED Candidates for this exact
    failure class on this Clip (caller is responsible for counting from
    Candidate history, same pattern as autopilot's silent-retry counting).
    """
    try:
        code = ProductionFailureCode(failure_code)
    except ValueError:
        # An unmapped/unknown failure code is never silently retried —
        # treat as requiring human review rather than guessing an action.
        return FailureRoutingDecision(
            failure_code=failure_code,
            action=ACTION_HUMAN_REVIEW_REQUIRED,
            reason="UNMAPPED_FAILURE_CODE",
            attempt=prior_attempts + 1,
            max_attempts=DEFAULT_MAX_ATTEMPTS,
            blocking=True,
        )

    max_attempts = _MAX_ATTEMPTS_BY_CODE.get(code, DEFAULT_MAX_ATTEMPTS)
    attempt = prior_attempts + 1
    budget_exhausted = attempt > max_attempts

    if code in {
        ProductionFailureCode.REFERENCE_AUTHORITY_FAILED,
        ProductionFailureCode.VOICE_AUTHORITY_FAILED,
        ProductionFailureCode.CANONICAL_SOURCE_MISMATCH,
        ProductionFailureCode.REFERENCE_AUTHORITY_CONTRADICTION,
        ProductionFailureCode.COMFYUI_PROMPT_PARITY_FAILED,
    }:
        # Section 12: never waste an H3 render on a deterministic setup
        # failure — block before submission, not after.
        return FailureRoutingDecision(
            failure_code=code.value,
            action=ACTION_BLOCK_SYSTEM,
            reason="SYSTEM_AUTHORITY_FAILURE_NO_RENDER_SPENT",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=True,
        )

    if code is ProductionFailureCode.PROMPT_COMPILER_INVARIANT_FAILED:
        # A validated ClipSpec failed deterministic prompt compilation twice
        # in a row -- a prompt-compiler software defect, not a recoverable
        # planning/persistence failure. Never route back to the LLM planner.
        return FailureRoutingDecision(
            failure_code=code.value,
            action=ACTION_BLOCK_SYSTEM,
            reason="PROMPT_COMPILER_INVARIANT_FAILED_NO_REPLAN",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=True,
        )

    if code is ProductionFailureCode.H3_PROMPT_COMPILATION_FAILED:
        # CASE D: valid ClipSpec, deterministic prompt-projection failure.
        # Retry means recompiling the SAME validated ClipSpec, never
        # re-planning/re-calling the LLM.
        return FailureRoutingDecision(
            failure_code=code.value,
            action=RetryAction.REROLL.value,
            reason="DETERMINISTIC_PROMPT_RECOMPILE_NOT_REPLAN",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
            retry_action=RetryAction.REROLL,
        )

    if budget_exhausted:
        return FailureRoutingDecision(
            failure_code=code.value,
            action=ACTION_HUMAN_REVIEW_REQUIRED,
            reason="RETRY_BUDGET_EXHAUSTED",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=True,
        )

    if code is ProductionFailureCode.UNEXPECTED_SPEECH_DETECTED:
        if speaker_fix_eligible and not already_used_speaker_fix:
            return FailureRoutingDecision(
                failure_code=code.value,
                action=RetryAction.SPEAKER_FIX_5CTX.value,
                reason="AUDIO_CARRYOVER_SUSPECTED",
                attempt=attempt,
                max_attempts=max_attempts,
                blocking=False,
                retry_action=RetryAction.SPEAKER_FIX_5CTX,
            )
        return FailureRoutingDecision(
            failure_code=code.value,
            action=RetryAction.REROLL.value,
            reason="UNEXPECTED_SPEECH_REROLL",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
            retry_action=RetryAction.REROLL,
        )

    if code is ProductionFailureCode.DIALOGUE_DURATION_OVER_BUDGET:
        action = ACTION_DIALOGUE_FIT_REPAIR if attempt == 1 else ACTION_CONTINUATION_SPLIT
        return FailureRoutingDecision(
            failure_code=code.value,
            action=action,
            reason="DIALOGUE_BUDGET_REPAIR_NOT_REROLL",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
        )

    if code in {
        ProductionFailureCode.DIALOGUE_TRUNCATED,
        ProductionFailureCode.DIALOGUE_ADHERENCE_FAILED,
        ProductionFailureCode.H3_SPEECH_ADHERENCE_FAILURE,
    }:
        return FailureRoutingDecision(
            failure_code=code.value,
            action=ACTION_CONTINUATION_SPLIT,
            reason="SHORTEN_SPLIT_NOT_BLIND_REROLL",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
        )

    if code in {
        ProductionFailureCode.LLM_QUALITY_GATE_FAILED,
    }:
        return FailureRoutingDecision(
            failure_code=code.value,
            action=RetryAction.REWRITE.value,
            reason="STORY_INCONSISTENCY_REWRITE",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
            retry_action=RetryAction.REWRITE,
        )

    if code in {
        ProductionFailureCode.TEMPORAL_DRIFT,
        ProductionFailureCode.VISUAL_CONTINUITY_WARNING,
        ProductionFailureCode.POST_RENDER_QC_FAILED,
    }:
        return FailureRoutingDecision(
            failure_code=code.value,
            action=RetryAction.REROLL.value,
            reason="MODEL_ADHERENCE_REROLL_FIRST",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
            retry_action=RetryAction.REROLL,
        )

    if code in {
        ProductionFailureCode.LLM_START_FAILED,
        ProductionFailureCode.LLM_SCHEMA_INVALID,
        ProductionFailureCode.RESOURCE_TRANSITION_FAILED,
        ProductionFailureCode.COMFYUI_SUBMIT_FAILED,
        ProductionFailureCode.RENDER_FAILED,
        ProductionFailureCode.DIALOGUE_REPLAN_REQUIRED,
    }:
        # Infrastructure/lifecycle failures are technical, not creative —
        # bounded retry of the same submission, then human review.
        return FailureRoutingDecision(
            failure_code=code.value,
            action=RetryAction.REROLL.value,
            reason="TECHNICAL_FAILURE_BOUNDED_RETRY",
            attempt=attempt,
            max_attempts=max_attempts,
            blocking=False,
            retry_action=RetryAction.REROLL,
        )

    return FailureRoutingDecision(
        failure_code=code.value,
        action=ACTION_HUMAN_REVIEW_REQUIRED,
        reason="NO_ROUTING_RULE_DEFINED",
        attempt=attempt,
        max_attempts=max_attempts,
        blocking=True,
    )
