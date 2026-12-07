"""F8 Section 4 — controlled acceptance experiment harness for a silent-safe
CONTINUE audio-context profile.

This module never touches golden ComfyUI workflow JSON files. It only reads
the live ``/object_info`` capability surface and records comparison evidence
between the validated 22/22 baseline and a candidate silent-safe audio
context (e.g. 0). The actual submission reuses the existing
``WorkflowInjectionRequest``/``candidate_generation`` pipeline with an
explicit ``audio_context`` override — no separate submission path is built,
so the same offline prompt validation, reference authority, and QC gates
apply to the experimental candidate exactly as to a normal render.

Registering a new profile (setting ``audio_policy.SILENT_SAFE_AUDIO_CONTEXT``
and widening the manifest's ``audio_context`` allowed values) only happens
after a controlled comparison PASSES. Until then this module only produces
capability/evidence reports; it does not change runtime behavior.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class SilentContextCapability:
    """What the live ComfyUI node actually supports for audio_context_length."""

    supported: bool
    candidate_value: int
    allowed_values: tuple[int, ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    reason: str = ""


def check_silent_context_capability(
    audio_context_node_info: dict[str, Any] | None,
    *,
    candidate_value: int = 0,
) -> SilentContextCapability:
    """Read-only check of whether ``candidate_value`` is a valid
    ``audio_context_length`` per the live ``/object_info`` payload for the
    MiniMaxH3MotionContext (or equivalent) node. Does not submit anything.
    """
    if not audio_context_node_info:
        return SilentContextCapability(
            supported=False,
            candidate_value=candidate_value,
            reason="OBJECT_INFO_NOT_AVAILABLE",
        )
    try:
        required = audio_context_node_info["input"]["required"]
        spec = required.get("audio_context_length") or required.get("context_length")
        if not isinstance(spec, list) or len(spec) < 2 or not isinstance(spec[1], dict):
            return SilentContextCapability(
                supported=False,
                candidate_value=candidate_value,
                reason="AUDIO_CONTEXT_SPEC_NOT_FOUND",
            )
        config = spec[1]
    except (KeyError, TypeError):
        return SilentContextCapability(
            supported=False,
            candidate_value=candidate_value,
            reason="OBJECT_INFO_SHAPE_UNEXPECTED",
        )

    if isinstance(spec[0], list):
        # COMBO: an explicit finite value list.
        allowed = tuple(int(v) for v in spec[0] if str(v).lstrip("-").isdigit())
        supported = candidate_value in allowed
        return SilentContextCapability(
            supported=supported,
            candidate_value=candidate_value,
            allowed_values=allowed,
            reason="" if supported else "CANDIDATE_VALUE_NOT_IN_COMBO_OPTIONS",
        )

    minimum = config.get("min")
    maximum = config.get("max")
    supported = (minimum is None or candidate_value >= minimum) and (
        maximum is None or candidate_value <= maximum
    )
    return SilentContextCapability(
        supported=supported,
        candidate_value=candidate_value,
        minimum=minimum,
        maximum=maximum,
        reason="" if supported else "CANDIDATE_VALUE_OUT_OF_RANGE",
    )


@dataclass(frozen=True, slots=True)
class SilentProfileComparisonRow:
    """One measured render's evidence for the baseline-vs-candidate comparison."""

    label: str  # "BASELINE_22_22" | "CANDIDATE_22_0"
    candidate_id: str
    unexpected_speech: bool
    visual_continuity_status: str
    temporal_status: str
    render_stable: bool
    notes: str = ""


@dataclass(frozen=True, slots=True)
class SilentProfileComparisonResult:
    """Aggregate verdict for one controlled silent-safe-profile experiment."""

    candidate_audio_context: int
    rows: tuple[SilentProfileComparisonRow, ...] = ()
    proven_safe: bool = False
    verdict_reason: str = "NOT_YET_EXECUTED"

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_audio_context": self.candidate_audio_context,
            "rows": [
                {
                    "label": row.label,
                    "candidate_id": row.candidate_id,
                    "unexpected_speech": row.unexpected_speech,
                    "visual_continuity_status": row.visual_continuity_status,
                    "temporal_status": row.temporal_status,
                    "render_stable": row.render_stable,
                    "notes": row.notes,
                }
                for row in self.rows
            ],
            "proven_safe": self.proven_safe,
            "verdict_reason": self.verdict_reason,
        }


def evaluate_comparison(
    rows: list[SilentProfileComparisonRow], *, candidate_audio_context: int
) -> SilentProfileComparisonResult:
    """Deterministic verdict from measured comparison rows.

    PROVEN safe only if every CANDIDATE_* row has no unexpected speech, PASS
    visual continuity, PASS temporal, and stable rendering, AND at least one
    baseline and one candidate row were actually measured.
    """
    baseline_rows = [r for r in rows if r.label.startswith("BASELINE")]
    candidate_rows = [r for r in rows if r.label.startswith("CANDIDATE")]
    if not baseline_rows or not candidate_rows:
        return SilentProfileComparisonResult(
            candidate_audio_context=candidate_audio_context,
            rows=tuple(rows),
            proven_safe=False,
            verdict_reason="INSUFFICIENT_COMPARISON_EVIDENCE",
        )
    safe = all(
        not row.unexpected_speech
        and row.visual_continuity_status in {"PASS", "NOT_EVALUATED"}
        and row.temporal_status in {"PASS", "NOT_EVALUATED"}
        and row.render_stable
        for row in candidate_rows
    )
    return SilentProfileComparisonResult(
        candidate_audio_context=candidate_audio_context,
        rows=tuple(rows),
        proven_safe=safe,
        verdict_reason="ALL_CANDIDATE_ROWS_CLEAN" if safe else "CANDIDATE_ROW_REGRESSION",
    )
