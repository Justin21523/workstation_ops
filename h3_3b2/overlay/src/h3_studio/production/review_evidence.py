"""Shared, explicit human review evidence for every review client."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import CandidateReviewEvidence
from h3_studio.story.schemas import ConfirmedMemoryDeltaInput

EndingConfirmation = Literal["MATCHES_PLANNED", "EDITED_ACTUAL", "NOT_CONFIRMED"]


class ReviewEvidence(BaseModel):
    """The only review payload allowed to advance canonical story evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str = Field(min_length=1)
    scope: str = "CANDIDATE"
    qc_results: dict[str, bool] = Field(default_factory=dict)
    confirmed_event_ids: tuple[str, ...] = ()
    exit_condition_met: bool = False
    ending_confirmation: EndingConfirmation = "NOT_CONFIRMED"
    actual_ending_state: dict[str, Any] | None = None
    actual_first_speaker: str | None = None
    actual_last_speaker: str | None = None
    speaker_observation: dict[str, Any] = Field(default_factory=dict)
    continuity_observation: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    reviewed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # F8 Section 6: explicit human override required to approve a SILENT
    # Candidate whose raw latent has RECOGNIZABLE_UNEXPECTED_SPEECH and no
    # validated silent-safe continuation profile exists. Never inferred.
    silent_canonical_safety_override: bool = False
    # LF2-R4T-F14-B3-2: reviewer-confirmed canonical narrative-state deltas.
    # Strictly typed end to end -- never degraded to list[dict[str, Any]] at
    # this boundary. Optional, empty by default: a Clip that establishes no
    # durable semantic state approves exactly as it did before B3.
    confirmed_memory_deltas: tuple[ConfirmedMemoryDeltaInput, ...] = ()

    @model_validator(mode="after")
    def validate_ending(self) -> ReviewEvidence:
        if self.ending_confirmation == "EDITED_ACTUAL" and not self.actual_ending_state:
            raise ValueError("EDITED_ACTUAL requires actual_ending_state")
        if self.ending_confirmation == "NOT_CONFIRMED" and self.actual_ending_state:
            raise ValueError("NOT_CONFIRMED cannot carry actual ending evidence")
        return self

    @property
    def can_approve(self) -> bool:
        return self.ending_confirmation in {"MATCHES_PLANNED", "EDITED_ACTUAL"}

    def to_snapshot(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def persist_review_evidence(session: Session, evidence: ReviewEvidence) -> CandidateReviewEvidence:
    """Append one idempotent immutable review receipt."""
    snapshot = evidence.to_snapshot()
    import hashlib
    import json

    evidence_hash = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    candidate_uuid = uuid.UUID(evidence.candidate_id)
    existing = session.scalar(
        select(CandidateReviewEvidence).where(
            CandidateReviewEvidence.idempotency_key
            == f"review-evidence:{evidence.candidate_id}:{evidence_hash}"
        )
    )
    if existing is not None:
        return existing
    revision = (
        session.scalar(
            select(func.max(CandidateReviewEvidence.revision)).where(
                CandidateReviewEvidence.candidate_id == candidate_uuid
            )
        )
        or 0
    ) + 1
    row = CandidateReviewEvidence(
        candidate_id=candidate_uuid,
        revision=revision,
        evidence_json=snapshot,
        evidence_hash=evidence_hash,
        idempotency_key=f"review-evidence:{evidence.candidate_id}:{evidence_hash}",
        reviewed_at=evidence.reviewed_at,
    )
    session.add(row)
    session.flush()
    return row
