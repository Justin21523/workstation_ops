"""LF2-R4T-F15-G-P2: classify a Phase-B failure's retry eligibility.

Root cause (see docs/LF2-R4T-F15-G2 report): a synchronous Phase-B failure
lands a ProductionCommand in ``FAILED_RETRYABLE`` with a freshly-stamped
``heartbeat_at`` (``stages.py::touch_command`` always refreshes it), so the
only existing recovery path -- ``continuous_production.py::
recover_production_commands``'s staleness sweep (default
``lease_timeout_sec=300``) -- cannot reclaim it for up to 5 minutes, even
though ``ProductionCommand.idempotency_key`` (DB-unique) and
``Candidate.production_command_key`` (resume-not-duplicate lookup) already
make an immediate retry safe.

Binding correction: do NOT immediately retry merely because status ==
``FAILED_RETRYABLE`` -- a deterministic failure (a quality-gate/prompt-
contract/timing-budget/schema violation) will fail identically on
immediate retry and must not spend a bounded-retry budget pretending
otherwise. Only genuinely transient infrastructure/resource failures are
eligible for ``IMMEDIATE_TRANSIENT_RETRY``.
"""

from __future__ import annotations

from enum import StrEnum


class RetryDisposition(StrEnum):
    IMMEDIATE_TRANSIENT_RETRY = "IMMEDIATE_TRANSIENT_RETRY"
    RECOVERABLE_LATER = "RECOVERABLE_LATER"
    NON_RETRYABLE_SOFTWARE_OR_CONTRACT_FAILURE = "NON_RETRYABLE_SOFTWARE_OR_CONTRACT_FAILURE"
    HUMAN_REQUIRED = "HUMAN_REQUIRED"


# Deterministic failures: the SAME inputs will produce the SAME error on
# immediate retry. These are error codes actually raised by this repository's
# domain layer (ClipQualityGateError, H3PromptCompilationError,
# SpeechAuthorityViolation, prompt-contract audit, reference/voice parity,
# canonical-authority checks, schema validation) -- never immediate-retried.
_NON_RETRYABLE_PREFIXES: tuple[str, ...] = (
    "DIALOGUE_DURATION_OVER_BUDGET",
    "LIKELY_DIALOGUE_TRUNCATION",
    "SPEECH_REQUIREMENT_",
    "SILENT_EXECUTION_PROMPT_SPEECH_LEAK",
    "RESOLVED_EXECUTION_INTENT_CONTRADICTION",
    "DIALOGUE_DUPLICATED_IN_EXECUTION_PROMPT",
    "H3_PROMPT_CONTRACT_AUDIT_FAILED",
    "H3_PROMPT_SEMANTIC_COVERAGE_FAILED",
    "PROMPT_RUNTIME_PARITY_FAILURE",
    "PROMPT_PARITY_MISMATCH",
    "PROMPT_COMPILER_INVARIANT_FAILED",
    "REFERENCE_AUTHORITY_PARITY",
    "VOICE_AUTHORITY_PARITY_FAILED",
    "ABSENT_CHARACTER_IDENTITY_LEAK",
    "ENDING_STATE_CONTRADICTORY",
    "CLIP_QUALITY_GATE_FAILED",
    "EXECUTABLE_CLIPSPEC_UNRESOLVED",
    "CLIPSPEC_SCHEMA",
)

# Genuinely transient infrastructure/resource classes -- worth one immediate
# bounded retry with the same inputs, since the SAME request may simply
# succeed a moment later.
_IMMEDIATE_TRANSIENT_PREFIXES: tuple[str, ...] = (
    "COMFYUI_CONNECTION_",
    "COMFYUI_TRANSPORT_",
    "COMFYUI_TIMEOUT",
    "RESOURCE_ACQUIRE_TIMEOUT",
    "RESOURCE_UNAVAILABLE",
    "SERVICE_UNAVAILABLE",
    "TARGET_RESOLUTION_FAILED",
)

# Requires a human decision -- never auto-retried, immediate or later.
_HUMAN_REQUIRED_PREFIXES: tuple[str, ...] = (
    "REJECTED_CANDIDATE_CONTINUATION_SOURCE",
    "MIGRATION_APPROVAL_REQUIRED",
    "HUMAN_REVIEW_REQUIRED",
)


def classify_retry_disposition(error_code: str | None) -> RetryDisposition:
    """Pure, deterministic classification from an error code string.

    Unknown codes default to ``RECOVERABLE_LATER`` (the existing
    staleness-sweep path) -- never ``IMMEDIATE_TRANSIENT_RETRY`` for an
    unrecognized failure, since an immediate retry is only safe when the
    failure class is positively known to be transient.
    """

    code = (error_code or "").strip().upper()
    if not code:
        return RetryDisposition.RECOVERABLE_LATER
    if any(code.startswith(prefix) for prefix in _HUMAN_REQUIRED_PREFIXES):
        return RetryDisposition.HUMAN_REQUIRED
    if any(code.startswith(prefix) for prefix in _NON_RETRYABLE_PREFIXES):
        return RetryDisposition.NON_RETRYABLE_SOFTWARE_OR_CONTRACT_FAILURE
    if any(code.startswith(prefix) for prefix in _IMMEDIATE_TRANSIENT_PREFIXES):
        return RetryDisposition.IMMEDIATE_TRANSIENT_RETRY
    return RetryDisposition.RECOVERABLE_LATER


__all__ = ["RetryDisposition", "classify_retry_disposition"]
