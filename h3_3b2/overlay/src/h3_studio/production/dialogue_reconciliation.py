"""P12.13 -- read-only Canonical Reconciliation over the EXISTING durable continuation state (R3).

Separates six kinds of truth that must never be mixed:
  APPROVED_CANONICAL     segment APPROVED with an APPROVED candidate  (the only valid draft basis)
  IN_PROGRESS            the CURRENT segment (candidates may exist but are unapproved)
  PERSISTED_REMAINING    later segments: exact text persisted, nothing rendered
  SPECULATIVE_FUTURE     Cydonia's intent beyond the arc (sidecar), never canon
  UNAPPROVED_CANDIDATE   rendered/pending candidate of the current clip
  REJECTED_EVIDENCE      rejected/failed/aborted candidates: evidence only, never a basis

Nothing here writes to the database; it only reads rows the existing state machine already owns.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
)
from h3_studio.domain.enums import CandidateStatus
from h3_studio.production.dialogue_continuation import arc_segment_content

REJECTED_LIKE = {CandidateStatus.REJECTED, CandidateStatus.FAILED, CandidateStatus.ABORTED}


@dataclass
class SegmentReconciliation:
    segment_index: int
    classification: str
    segment_status: str
    clip_id: uuid.UUID | None
    approved_candidate_id: uuid.UUID | None
    source_dialogue_sha256: str
    speaker_sequence: list[str]
    unapproved_candidate_ids: list[uuid.UUID] = field(default_factory=list)
    rejected_candidate_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass
class ReconciliationReport:
    continuation_id: str
    plan_status: str
    current_segment_index: int
    segment_count: int
    segments: list[SegmentReconciliation]
    speculative_future: dict[str, Any]
    violations: list[str]

    @property
    def ok(self) -> bool:
        return not self.violations


def reconcile_plan(session: Session, plan: DialogueContinuationPlanRecord) -> ReconciliationReport:
    rows = list(
        session.scalars(
            select(DialogueContinuationSegmentRecord)
            .where(DialogueContinuationSegmentRecord.plan_id == plan.id)
            .order_by(DialogueContinuationSegmentRecord.segment_index)
        )
    )
    violations: list[str] = []
    out: list[SegmentReconciliation] = []
    expected_current = None
    for row in rows:
        cands: list[Candidate] = []
        if row.clip_id is not None:
            cands = list(session.scalars(select(Candidate).where(Candidate.clip_id == row.clip_id)))
        rejected = [c.id for c in cands if c.status in REJECTED_LIKE]
        unapproved = [c.id for c in cands if c.status not in REJECTED_LIKE and c.id != row.approved_candidate_id]
        if row.status == "APPROVED":
            approved = next((c for c in cands if c.id == row.approved_candidate_id), None)
            if approved is None or approved.status != CandidateStatus.APPROVED:
                violations.append(f"SEGMENT_{row.segment_index}_APPROVED_WITHOUT_APPROVED_CANDIDATE")
            cls = "APPROVED_CANONICAL"
        elif row.segment_index == plan.current_segment_index and plan.status == "ACTIVE":
            cls = "IN_PROGRESS"
            expected_current = row.segment_index
        else:
            cls = "PERSISTED_REMAINING"
            if row.approved_candidate_id is not None:
                violations.append(f"SEGMENT_{row.segment_index}_NOT_APPROVED_BUT_HAS_APPROVED_CANDIDATE")
            if row.clip_id is not None and row.segment_index > plan.current_segment_index:
                violations.append(f"SEGMENT_{row.segment_index}_FUTURE_CLIP_ALREADY_MATERIALIZED")
        out.append(
            SegmentReconciliation(
                row.segment_index, cls, row.status, row.clip_id, row.approved_candidate_id, row.dialogue_sha256,
                [str(x.get("speaker_key")) for x in (row.speaker_sequence_json or []) if isinstance(x, dict)],
                unapproved, rejected,
            )
        )
    approved_idx = [s.segment_index for s in out if s.classification == "APPROVED_CANONICAL"]
    if approved_idx != list(range(1, len(approved_idx) + 1)):
        violations.append("APPROVED_SEGMENTS_NOT_A_CONTIGUOUS_PREFIX")  # no skipped segment
    if plan.status == "ACTIVE" and plan.current_segment_index != len(approved_idx) + 1:
        violations.append("CURRENT_INDEX_DOES_NOT_FOLLOW_APPROVED_PREFIX")
    if plan.status == "COMPLETED" and len(approved_idx) != plan.segment_count:
        violations.append("COMPLETED_WITH_UNAPPROVED_SEGMENTS")
    sidecar = (plan.allocation_json or {}).get("creative_director") or {}
    return ReconciliationReport(
        plan.continuation_id, plan.status, plan.current_segment_index, plan.segment_count, out,
        sidecar.get("speculative_future") or {"status": "NONE", "intents": []}, violations,
    )


def approved_draft_basis(session: Session, plan: DialogueContinuationPlanRecord, segment_index: int) -> dict[str, Any] | None:
    """The ONLY legitimate basis for drafting segment N: segment N-1's APPROVED actual ending state.
    Rejected / rerolled / unapproved candidates and speculative intent are never returned."""
    if segment_index <= 1:
        return None
    prev = session.scalar(
        select(DialogueContinuationSegmentRecord).where(
            DialogueContinuationSegmentRecord.plan_id == plan.id,
            DialogueContinuationSegmentRecord.segment_index == segment_index - 1,
        )
    )
    if prev is None or prev.status != "APPROVED" or prev.approved_candidate_id is None or prev.clip_id is None:
        return None
    cand = session.get(Candidate, prev.approved_candidate_id)
    clip = session.get(Clip, prev.clip_id)
    if cand is None or clip is None or cand.status != CandidateStatus.APPROVED:
        return None
    return {"from_segment_index": prev.segment_index, "approved_candidate_id": str(cand.id), "actual_ending_state": dict(clip.actual_ending_state_json or {})}


def prompt_safe_view(plan: DialogueContinuationPlanRecord, segment_index: int) -> dict[str, Any]:
    """What a prompt/LLM may see for this segment: its OWN exact turns and counts only - no future text,
    no speculative intent (future leakage guard)."""
    seg = arc_segment_content(plan, segment_index) or {}
    total_turns_after = sum(
        len(s.get("turns") or ()) for s in ((plan.allocation_json or {}).get("dialogue_arc") or {}).get("segments", ()) if s.get("segment_index", 0) > segment_index
    )
    return {
        "continuation_id": plan.continuation_id,
        "segment_index": segment_index,
        "segment_count": plan.segment_count,
        "turns": [{"order": t.get("order"), "speaker_key": t.get("speaker_key"), "text": t.get("text")} for t in seg.get("turns") or ()],
        "is_silent": bool(seg.get("is_silent")),
        "later_turn_fragments_remaining": total_turns_after,
    }


__all__ = ["reconcile_plan", "approved_draft_basis", "prompt_safe_view", "ReconciliationReport", "SegmentReconciliation"]
