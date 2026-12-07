"""Pre-H3 reliability gate (Batch K).

This is deliberately an *aggregator*, not a second validation
implementation. Every check below reads an already-computed, already-
authoritative result from its one real source -- it never recomputes
canonical-predecessor, speaker-binding, timing, or workflow validity with a
subtly different formula. Reaching ``evaluate_pre_h3_readiness`` at all
already implies planning, quality-gate validation, and candidate persistence
succeeded (a failure at any of those stages raises before this point is
ever reached) -- this gate's job is to catch the remaining, genuinely
separate class of preventable error: state that could have drifted or gone
stale between candidate preparation and the moment of real H3 submission
(resource ownership, ComfyUI health, and the canonical predecessor still
being the one actually used).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PreH3ReadinessResult:
    ready: bool
    checks: dict[str, bool] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()


def evaluate_pre_h3_readiness(
    *,
    candidate_status: str,
    canonical_predecessor_candidate_id: str | None,
    expected_canonical_predecessor_candidate_id: str | None,
    resource_owner_reconciled: bool,
    comfyui_available: bool,
) -> PreH3ReadinessResult:
    """Aggregate already-computed results into a single go/no-go decision.

    Required: ``PREVENTABLE_PLAN_ERROR_REACHES_H3 = FALSE`` -- if this
    returns ``ready=False``, the caller must abort before any ComfyUI
    submission.
    """

    checks: dict[str, bool] = {}
    reasons: list[str] = []

    checks["candidate_status_submittable"] = candidate_status in {
        "PREPARED",
        "QUEUED",
        "GENERATING",
    }
    if not checks["candidate_status_submittable"]:
        reasons.append(f"CANDIDATE_STATUS_NOT_SUBMITTABLE:{candidate_status}")

    checks["canonical_predecessor_unchanged"] = (
        expected_canonical_predecessor_candidate_id is None
        or canonical_predecessor_candidate_id == expected_canonical_predecessor_candidate_id
    )
    if not checks["canonical_predecessor_unchanged"]:
        reasons.append("CANONICAL_PREDECESSOR_CHANGED_SINCE_PLANNING")

    checks["resource_owner_reconciled"] = bool(resource_owner_reconciled)
    if not checks["resource_owner_reconciled"]:
        reasons.append("RESOURCE_OWNER_NOT_RECONCILED")

    checks["comfyui_available"] = bool(comfyui_available)
    if not checks["comfyui_available"]:
        reasons.append("COMFYUI_UNAVAILABLE")

    ready = all(checks.values())
    return PreH3ReadinessResult(ready=ready, checks=checks, reasons=tuple(reasons))
