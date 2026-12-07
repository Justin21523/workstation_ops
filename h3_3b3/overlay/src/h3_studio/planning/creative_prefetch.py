# backend/src/h3_studio/planning/creative_prefetch.py
"""Non-authoritative N/N+1 creative drafts (P11).

While H3 renders Clip N, the CREATIVE_WRITER may draft Clip N+1. A draft:
  * is never a StoryPacket, ExecutableClipSpec, Canonical or ComfyUI input;
  * can reach the existing story compiler only as *hints*, and only after
    Clip N has an approved canonical candidate with an actual ending state.
The compiler, ReferenceAuthority and Candidate lifecycle remain the authorities.
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

CREATIVE_DRAFT_CAPABILITY = "creative_draft"


class DialogueDraftLine(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Suggestion only; the real speaker/slot binding comes from ReferenceAuthority.
    speaker_hint: str = Field(min_length=1)
    text: str = Field(min_length=1)
    emotion: str | None = None


class CreativePrefetchDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    authoritative: Literal[False] = False
    source_role: Literal["CREATIVE_WRITER"] = "CREATIVE_WRITER"
    for_clip_index: int = Field(ge=2)
    # Clip N this draft was prepared alongside (N = for_clip_index - 1).
    basis_clip_index: int = Field(ge=1)
    creative_intent: str = Field(min_length=1)
    dialogue: tuple[DialogueDraftLine, ...] = ()
    camera_plan: str | None = None
    action_performance: str | None = None
    emotional_arc: str | None = None
    character_reactions: tuple[str, ...] = ()
    reference_suggestions: tuple[str, ...] = ()
    structured: bool = True

    def model_post_init(self, __context: Any) -> None:
        if self.basis_clip_index != self.for_clip_index - 1:
            raise ValueError("draft basis must be Clip N-1 of the target clip")

    @property
    def content_sha256(self) -> str:
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ApprovedEndingEvidence(BaseModel):
    """Facts read from the Production DB / review flow -- never from the LLM."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    clip_index: int = Field(ge=1)
    canonical_candidate_id: str = Field(min_length=1)
    qc_passed: bool
    owner_approved: bool
    actual_ending_state: dict[str, Any]


class CreativeCompilerInput(BaseModel):
    """Hints for the existing compiler. Not a StoryPacket; no authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    authoritative: Literal[False] = False
    for_clip_index: int
    draft_sha256: str
    basis_canonical_candidate_id: str
    actual_ending_state: dict[str, Any]
    hints: CreativePrefetchDraft


class DraftNotFinalizable(ValueError):
    pass


def as_compiler_input(
    draft: CreativePrefetchDraft, evidence: ApprovedEndingEvidence
) -> CreativeCompilerInput:
    if evidence.clip_index != draft.basis_clip_index:
        raise DraftNotFinalizable("evidence is not for the draft's basis clip N")
    if not evidence.qc_passed:
        raise DraftNotFinalizable("Clip N has not passed QC")
    if not evidence.owner_approved:
        raise DraftNotFinalizable("Clip N has no owner approval")
    if not evidence.actual_ending_state:
        raise DraftNotFinalizable("Clip N has no actual approved ending state")
    return CreativeCompilerInput(
        for_clip_index=draft.for_clip_index,
        draft_sha256=draft.content_sha256,
        basis_canonical_candidate_id=evidence.canonical_candidate_id,
        actual_ending_state=evidence.actual_ending_state,
        hints=draft,
    )


_FENCE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


def parse_creative_draft(
    raw: str, *, for_clip_index: int, basis_clip_index: int
) -> CreativePrefetchDraft:
    """Strict JSON, with one bounded repair (fenced block extraction).

    Anything else is kept as a text-only draft (``structured=False``); contracts
    are never loosened to accept it.
    """
    candidates = [raw.strip()]
    fenced = _FENCE.search(raw)
    if fenced:
        candidates.append(fenced.group(1))
    for text in candidates:
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return CreativePrefetchDraft.model_validate(
                    {**data, "for_clip_index": for_clip_index,
                     "basis_clip_index": basis_clip_index, "structured": True}
                )
        except (json.JSONDecodeError, ValidationError):
            continue
    return CreativePrefetchDraft(
        for_clip_index=for_clip_index,
        basis_clip_index=basis_clip_index,
        creative_intent=raw.strip()[:4000] or "(empty draft)",
        structured=False,
    )


class PrefetchStatus(StrEnum):
    DRAFT = "DRAFT"
    STALE = "STALE"


def draft_status(draft: CreativePrefetchDraft, *, approved_ending_clip_index: int | None) -> PrefetchStatus:
    """A draft is STALE if Clip N was re-rolled/changed after drafting; callers
    pass the currently approved clip index (None until N is approved)."""
    if approved_ending_clip_index is not None and approved_ending_clip_index != draft.basis_clip_index:
        return PrefetchStatus.STALE
    return PrefetchStatus.DRAFT
