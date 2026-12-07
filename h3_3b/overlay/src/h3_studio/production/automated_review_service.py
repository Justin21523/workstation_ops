"""Automated QC review facade.

Autopilot is a client of the normal review command boundary.  This module
keeps the automated evidence construction explicit so automatic decisions do
not grow a second canonical-promotion path.
"""

from __future__ import annotations

import uuid
from typing import Any

from h3_studio.domain.enums import RetryAction
from h3_studio.production.review_evidence import ReviewEvidence


def build_automated_review_evidence(
    *,
    candidate_id: uuid.UUID,
    action: str,
    decision: Any,
    component_statuses: dict[str, dict[str, Any]],
) -> ReviewEvidence:
    return ReviewEvidence(
        candidate_id=str(candidate_id),
        scope="AUTOMATED_QC",
        qc_results={
            key: value.get("status") == "PASS"
            for key, value in component_statuses.items()
        },
        confirmed_event_ids=(),
        exit_condition_met=False,
        ending_confirmation=("MATCHES_PLANNED" if action == "approve" else "NOT_CONFIRMED"),
        notes=(
            "Autopilot explicit QC policy decision. "
            f"codes={','.join(decision.codes) or 'NONE'}"
            + (
                f" retry_action={decision.retry_action.value}"
                if decision.retry_action is not None
                else ""
            )
        ),
    )


async def execute_automated_review(
    request: Any,
    *,
    candidate_id: uuid.UUID,
    action: str,
    decision: Any,
    component_statuses: dict[str, dict[str, Any]],
    idempotency_key: str,
    retry_action: RetryAction | None = None,
) -> dict[str, Any]:
    from h3_studio.production.review_command_service import execute_review_command

    evidence = build_automated_review_evidence(
        candidate_id=candidate_id,
        action=action,
        decision=decision,
        component_statuses=component_statuses,
    )
    return await execute_review_command(
        request,
        candidate_id,
        action=action,
        review_evidence=evidence,
        reason=decision.reason,
        notes=evidence.notes,
        idempotency_key=idempotency_key,
        source="AUTOPILOT",
        execute_phase_b=True,
        retry_action=retry_action,
    )


__all__ = ["build_automated_review_evidence", "execute_automated_review"]
