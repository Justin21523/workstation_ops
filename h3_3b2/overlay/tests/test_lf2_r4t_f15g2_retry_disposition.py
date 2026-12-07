"""LF2-R4T-F15-G-P2 -- retry-disposition classifier.

Root cause: a synchronous Phase-B failure stamps a fresh heartbeat on the
ProductionCommand it moves to FAILED_RETRYABLE, so the only existing
recovery path (the 300s staleness sweep) cannot reclaim it sooner even
though retry is already idempotency-safe. Binding correction: do not
immediately retry a deterministic failure -- only a positively-known
transient infrastructure/resource failure is eligible.
"""

from __future__ import annotations

from h3_studio.production.retry_disposition import (
    RetryDisposition,
    classify_retry_disposition,
)


def test_deterministic_quality_gate_failures_are_never_immediate_retry() -> None:
    for code in (
        "DIALOGUE_DURATION_OVER_BUDGET",
        "SPEECH_REQUIREMENT_REQUIRED_NO_DIALOGUE",
        "RESOLVED_EXECUTION_INTENT_CONTRADICTION",
        "H3_PROMPT_CONTRACT_AUDIT_FAILED",
        "H3_PROMPT_SEMANTIC_COVERAGE_FAILED",
        "REFERENCE_AUTHORITY_PARITY: Audio 1 mismatch",
        "VOICE_AUTHORITY_PARITY_FAILED: DIALOGUE_SPEAKER_UNRESOLVED",
        "CLIP_QUALITY_GATE_FAILED",
    ):
        assert (
            classify_retry_disposition(code)
            == RetryDisposition.NON_RETRYABLE_SOFTWARE_OR_CONTRACT_FAILURE
        ), code


def test_transient_infrastructure_failures_are_immediate_retry() -> None:
    for code in (
        "COMFYUI_CONNECTION_REFUSED",
        "COMFYUI_TIMEOUT",
        "RESOURCE_ACQUIRE_TIMEOUT",
        "SERVICE_UNAVAILABLE",
        "TARGET_RESOLUTION_FAILED",
    ):
        assert classify_retry_disposition(code) == RetryDisposition.IMMEDIATE_TRANSIENT_RETRY, code


def test_human_required_codes_never_auto_retry() -> None:
    assert (
        classify_retry_disposition("REJECTED_CANDIDATE_CONTINUATION_SOURCE")
        == RetryDisposition.HUMAN_REQUIRED
    )
    assert (
        classify_retry_disposition("MIGRATION_APPROVAL_REQUIRED")
        == RetryDisposition.HUMAN_REQUIRED
    )


def test_unknown_code_defaults_to_recoverable_later_never_immediate() -> None:
    """An unrecognized failure class must never be assumed safe to retry
    immediately -- default to the existing (slower but safe) sweep path."""
    assert classify_retry_disposition("SOME_NEW_UNSEEN_ERROR") == RetryDisposition.RECOVERABLE_LATER
    assert classify_retry_disposition(None) == RetryDisposition.RECOVERABLE_LATER
    assert classify_retry_disposition("") == RetryDisposition.RECOVERABLE_LATER


def test_generic_phase_b_failed_label_is_not_misclassified_as_transient() -> None:
    """PHASE_B_FAILED is the pre-P15G2 generic fallback label (masked the
    real .code before the error_code/.code fix in review_command_service.py)
    -- it carries no information about whether the underlying cause was
    deterministic or transient, so it must default to RECOVERABLE_LATER,
    never IMMEDIATE_TRANSIENT_RETRY."""
    assert classify_retry_disposition("PHASE_B_FAILED") == RetryDisposition.RECOVERABLE_LATER
