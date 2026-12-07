"""F11 fail-closed automatic QC decision policy."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

QC_POLICY_VERSION = "f11-qc-policy-v1"


class AutopilotMode(StrEnum):
    OFF = "OFF"
    QC_ONLY = "QC_ONLY"
    ASSISTED = "ASSISTED"
    AUTONOMOUS_ACCEPTANCE = "AUTONOMOUS_ACCEPTANCE"
    AUTONOMOUS_PRODUCTION = "AUTONOMOUS_PRODUCTION"


class QCPolicyProfile(StrEnum):
    STRICT_ACCEPTANCE = "STRICT_ACCEPTANCE"
    SAFE_PRODUCTION = "SAFE_PRODUCTION"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class AutomaticDecision(StrEnum):
    AUTO_APPROVE = "AUTO_APPROVE"
    AUTO_REJECT = "AUTO_REJECT"
    HOLD_FOR_HUMAN = "HOLD_FOR_HUMAN"
    RETRY_QC = "RETRY_QC"
    SYSTEM_BLOCKED = "SYSTEM_BLOCKED"


DETERMINISTIC_BLOCKING_CODES = frozenset(
    {
        "CANONICAL_SOURCE_MISMATCH",
        "REFERENCE_AUTHORITY_FAILED",
        "VOICE_AUTHORITY_FAILED",
        "VOICE_AUTHORITY_PARITY_FAILED",
        "PROMPT_DIALOGUE_PARITY_FAILED",
        "WRONG_STORY_POSITION",
        "BEAT_EVENT_ALLOCATION_VIOLATION",
        "LLM_EVENT_OUTSIDE_CURRENT_SCHEDULE",
    }
)

MODEL_BLOCKING_CODES = frozenset(
    {
        "UNEXPECTED_SPEECH_DETECTED",
        "RECOGNIZABLE_UNEXPECTED_SPEECH",
        "WRONG_SPEAKER",
        "DIALOGUE_TRUNCATED",
        "MAJOR_DIALOGUE_MISMATCH",
        "DIALOGUE_ADHERENCE_FAILED",
        "DIALOGUE_DURATION_OVER_BUDGET",
        "SEVERE_TEMPORAL_DRIFT",
        "TEMPORAL_DRIFT",
        "SEVERE_CONTINUITY_BREAK",
        "MEDIA_CORRUPT",
        "RENDER_INCOMPLETE",
        "POST_RENDER_QC_FAILED",
    }
)

MANDATORY_COMPONENTS = ("media", "speech_adherence", "temporal", "canonical_provenance")
STRICT_OPTIONAL_HUMAN_COMPONENTS = ("voice_identity", "perceptual_continuity")


@dataclass(frozen=True, slots=True)
class QCComponentResult:
    name: str
    status: str
    code: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AutomaticQualityDecision:
    decision: AutomaticDecision
    reason: str
    codes: tuple[str, ...] = ()
    retryable: bool = False
    allow_review_command: bool = False


def _component_code(name: str, component: dict[str, Any]) -> str:
    return str(component.get("code") or component.get("adapter_status") or name).upper()


def normalize_components(raw: dict[str, dict[str, Any]]) -> dict[str, QCComponentResult]:
    return {
        str(name): QCComponentResult(
            name=str(name),
            status=str(component.get("status", "NOT_EVALUATED")).upper(),
            code=_component_code(str(name), component),
            evidence=dict(component),
        )
        for name, component in raw.items()
        if isinstance(component, dict)
    }


def decide_quality(
    *,
    components: dict[str, dict[str, Any]],
    profile: QCPolicyProfile,
    mode: AutopilotMode,
    overall_status: str | None = None,
) -> AutomaticQualityDecision:
    """Return one fail-closed automatic decision from persisted evidence."""

    if mode is AutopilotMode.OFF:
        return AutomaticQualityDecision(AutomaticDecision.HOLD_FOR_HUMAN, "AUTOPILOT_OFF")
    if mode is AutopilotMode.QC_ONLY:
        return AutomaticQualityDecision(AutomaticDecision.HOLD_FOR_HUMAN, "QC_ONLY_MODE")
    if profile is QCPolicyProfile.HUMAN_REVIEW:
        return AutomaticQualityDecision(AutomaticDecision.HOLD_FOR_HUMAN, "HUMAN_REVIEW_PROFILE")

    normalized = normalize_components(components)
    if not normalized:
        return AutomaticQualityDecision(AutomaticDecision.RETRY_QC, "QUALITY_COMPONENTS_NOT_AVAILABLE", retryable=True)

    blocking_codes = tuple(
        dict.fromkeys(item.code for item in normalized.values() if item.status == "BLOCKING")
    )
    if any(code in DETERMINISTIC_BLOCKING_CODES for code in blocking_codes):
        return AutomaticQualityDecision(
            AutomaticDecision.SYSTEM_BLOCKED,
            "DETERMINISTIC_APPLICATION_TRUTH_FAILED",
            blocking_codes,
        )
    if blocking_codes:
        return AutomaticQualityDecision(
            AutomaticDecision.AUTO_REJECT,
            "MODEL_OUTPUT_BLOCKING_QC",
            blocking_codes,
            retryable=True,
            allow_review_command=True,
        )

    missing = tuple(name for name in MANDATORY_COMPONENTS if name not in normalized)
    if missing:
        return AutomaticQualityDecision(
            AutomaticDecision.RETRY_QC,
            "MANDATORY_QC_MISSING",
            tuple(name.upper() for name in missing),
            retryable=True,
        )

    not_pass = tuple(
        item.code
        for name, item in normalized.items()
        if name in MANDATORY_COMPONENTS and item.status != "PASS"
    )
    if not_pass:
        return AutomaticQualityDecision(
            AutomaticDecision.HOLD_FOR_HUMAN,
            "MANDATORY_QC_NOT_PASS",
            tuple(dict.fromkeys(not_pass)),
        )

    unevaluated = tuple(
        item.code
        for item in normalized.values()
        if item.status == "NOT_EVALUATED"
    )
    if profile is QCPolicyProfile.STRICT_ACCEPTANCE and unevaluated:
        return AutomaticQualityDecision(
            AutomaticDecision.HOLD_FOR_HUMAN,
            "STRICT_PROFILE_HAS_UNEVALUATED_QC",
            tuple(dict.fromkeys(unevaluated)),
        )

    strict_human = tuple(
        normalized[name].code
        for name in STRICT_OPTIONAL_HUMAN_COMPONENTS
        if name in normalized and normalized[name].status == "NOT_EVALUATED"
    )
    if mode is AutopilotMode.AUTONOMOUS_PRODUCTION and strict_human:
        return AutomaticQualityDecision(
            AutomaticDecision.HOLD_FOR_HUMAN,
            "PRODUCTION_PROFILE_REQUIRES_HUMAN_SEMANTIC_QC",
            strict_human,
        )

    warnings = tuple(
        dict.fromkeys(item.code for item in normalized.values() if item.status == "WARNING")
    )
    if profile is QCPolicyProfile.STRICT_ACCEPTANCE and warnings:
        return AutomaticQualityDecision(
            AutomaticDecision.HOLD_FOR_HUMAN,
            "STRICT_PROFILE_HAS_WARNINGS",
            warnings,
        )
    if mode is AutopilotMode.ASSISTED:
        return AutomaticQualityDecision(
            AutomaticDecision.HOLD_FOR_HUMAN,
            "ASSISTED_MODE_NEVER_AUTO_APPROVES",
            warnings,
        )
    if overall_status and str(overall_status).upper() not in {"PASS", "WARNING"}:
        return AutomaticQualityDecision(
            AutomaticDecision.HOLD_FOR_HUMAN,
            "OVERALL_STATUS_NOT_APPROVABLE",
            (str(overall_status).upper(),),
        )
    return AutomaticQualityDecision(
        AutomaticDecision.AUTO_APPROVE,
        "ALL_REQUIRED_QC_PASS",
        warnings,
        allow_review_command=True,
    )


__all__ = [
    "QC_POLICY_VERSION",
    "AutomaticDecision",
    "AutomaticQualityDecision",
    "AutopilotMode",
    "QCPolicyProfile",
    "decide_quality",
    "normalize_components",
]
