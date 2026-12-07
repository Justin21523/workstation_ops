"""Persistence and sequencing rules for executable dialogue continuations."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Clip,
    DialogueContinuationPlanRecord,
    DialogueContinuationSegmentRecord,
    Episode,
)
from h3_studio.domain.enums import ClipStatus
from h3_studio.production.dialogue_arc import DialogueArcPlan, validate_dialogue_arc_structure
from h3_studio.production.speech_contract import DialogueSegment, DialogueSplitPlan


class DialogueContinuationError(ValueError):
    """A continuation cannot be safely materialized or advanced."""


def materialize_dialogue_continuation(
    session: Session,
    *,
    project_id: uuid.UUID,
    episode_id: uuid.UUID,
    beat_id: uuid.UUID,
    dramatic_unit_id: str,
    split_plan: DialogueSplitPlan,
    accepted_clip_count: int,
    beat_max_clip_budget: int,
    existing_expansion_count: int = 0,
) -> DialogueContinuationPlanRecord:
    """Persist one immutable plan after the single fit repair still fails.

    Future segments are records, not render jobs.  The caller materializes
    only the current segment into a Clip after the preceding segment is
    approved, preventing an unapproved segment from becoming a LOAD source.
    """

    if split_plan.segment_count < 2:
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_REQUIRES_SPLIT")
    existing = session.scalar(
        select(DialogueContinuationPlanRecord).where(
            DialogueContinuationPlanRecord.continuation_id == split_plan.continuation_id
        )
    )
    if existing is not None:
        return existing
    active_in_beat = session.scalar(
        select(DialogueContinuationPlanRecord).where(
            DialogueContinuationPlanRecord.beat_id == beat_id,
            DialogueContinuationPlanRecord.status == "ACTIVE",
        )
    )
    if active_in_beat is not None and active_in_beat.continuation_id != split_plan.continuation_id:
        raise DialogueContinuationError(
            f"ACTIVE_CONTINUATION_PLAN_EXISTS: Beat {beat_id} already has active plan {active_in_beat.continuation_id}"
        )
    projected = int(accepted_clip_count) + int(existing_expansion_count) + split_plan.segment_count
    episode = session.get(Episode, episode_id)
    allocation_evidence: dict[str, Any] = {
        "status": "NOT_EVALUATED",
        "future_rebalance_required": True,
        "expanded_segment_count": split_plan.segment_count,
    }
    # LF2-R4T-F14-D1: a Beat's static max_clip_budget is no longer the live
    # pacing authority (see F14-C2) -- the same must hold here. Only refuse
    # to materialize when the runtime-first Episode allocator itself shows
    # the expansion is genuinely infeasible (would eat into future Beats'
    # authored minimums); a Beat legitimately needing more Clips than its
    # authored max, with Episode runtime to spare, must not be blocked by
    # the old bare `projected > beat_max_clip_budget` comparison.
    if episode is not None:
        from h3_studio.story.production_expansion_reserve import (
            resolve_production_expansion_reserve_policy,
        )
        from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator

        geometry = dict((episode.settings_json or {}).get("runtime_geometry") or {})
        start = float(geometry.get("start_effective_duration_sec", 5.166667))
        continuation = float(geometry.get("continuation_effective_duration_sec", 4.25))
        try:
            # LF2-R4T-F15-C: the allocator plans toward the (possibly
            # reduced) reserve-aware planning target; the actual feasibility
            # comparison below is ALWAYS against episode.target_runtime_sec
            # (the real, unchanged hard cap) -- never the reduced planning
            # target. Legacy behavior (reserve_clip_count=0, the default for
            # every Episode that predates this milestone or was never
            # explicitly configured) makes planning_runtime_target_sec ==
            # hard_runtime_cap_sec exactly, reproducing the pre-F15-C
            # baseline byte-for-byte.
            reserve_policy = resolve_production_expansion_reserve_policy(
                episode, continuation_effective_duration_sec=continuation
            )
            baseline = EpisodeRuntimeAllocator().allocate(
                episode,
                start_effective_duration_sec=start,
                continuation_effective_duration_sec=continuation,
                planning_target_runtime_sec=reserve_policy.planning_runtime_target_sec,
            )
            expanded_runtime = start + max(int(baseline["estimated_total_clip_count"]) + split_plan.segment_count - 2, 0) * continuation
            hard_runtime_cap_sec = float(episode.target_runtime_sec)
            if expanded_runtime > hard_runtime_cap_sec:
                raise DialogueContinuationError("DIALOGUE_REPLAN_REQUIRED: EPISODE_RUNTIME_INFEASIBLE")
            allocation_evidence = {
                "status": "RESOLVED",
                "allocation_version": baseline.get("allocation_version"),
                "geometry_version": baseline.get("geometry_version"),
                "baseline_estimated_total_clip_count": baseline.get("estimated_total_clip_count"),
                "expanded_estimated_total_clip_count": int(baseline["estimated_total_clip_count"]) + split_plan.segment_count - 1,
                "expanded_predicted_final_runtime_sec": round(expanded_runtime, 6),
                "added_runtime_sec": round(max(split_plan.segment_count - 1, 0) * continuation, 6),
                "future_rebalance_required": True,
                "reserve_policy": reserve_policy.to_dict(),
            }
        except ValueError as exc:
            if isinstance(exc, DialogueContinuationError):
                raise
            raise DialogueContinuationError(str(exc)) from exc
    else:
        # No Episode available to evaluate runtime feasibility -- fall back
        # to the legacy static-budget check rather than materializing an
        # unverifiable continuation.
        if projected > int(beat_max_clip_budget):
            raise DialogueContinuationError("DIALOGUE_REPLAN_REQUIRED")
    plan_id = uuid.uuid4()
    record = DialogueContinuationPlanRecord(
        id=plan_id,
        project_id=project_id,
        episode_id=episode_id,
        beat_id=beat_id,
        dramatic_unit_id=dramatic_unit_id,
        continuation_id=split_plan.continuation_id,
        source_dialogue_sha256=split_plan.source_dialogue_sha256,
        segment_count=split_plan.segment_count,
        current_segment_index=1,
        allocation_json=allocation_evidence,
        status="ACTIVE",
    )
    session.add(record)
    session.flush()
    for segment in split_plan.segments:
        text = segment.text
        speaker_metadata: dict[str, Any] = {
            "speaker_key": segment.speaker_key,
            "utterance_state": segment.utterance_state,
            "interrupts_turn_order": segment.interrupts_turn_order,
            "speech_rate": segment.speech_rate.value if segment.speech_rate is not None else None,
        }
        if segment.boundary_hint is not None:
            speaker_metadata["boundary_hint"] = segment.boundary_hint.model_dump(mode="json")
        session.add(
            DialogueContinuationSegmentRecord(
                project_id=project_id,
                episode_id=episode_id,
                beat_id=beat_id,
                plan_id=plan_id,
                continuation_id=segment.continuation_id,
                segment_index=segment.segment_index,
                segment_count=segment.segment_count,
                speaker_sequence_json=[speaker_metadata],
                dialogue_text=text,
                dialogue_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                planned_silent_head_sec=0.25 if segment.segment_index > 1 else 0.0,
                planned_silent_tail_sec=0.70 if segment.segment_index < segment.segment_count else 0.0,
                status="CURRENT" if segment.segment_index == 1 else "PLANNED",
            )
        )
    session.flush()
    return record


def materialize_dialogue_arc(
    session: Session,
    *,
    project_id: uuid.UUID,
    episode_id: uuid.UUID,
    beat_id: uuid.UUID,
    dramatic_unit_id: str,
    arc_plan: DialogueArcPlan,
    accepted_clip_count: int,
    beat_max_clip_budget: int,
    existing_expansion_count: int = 0,
) -> DialogueContinuationPlanRecord:
    """LF2-R4T-F14-D2: materialize a multi-turn DialogueArc through the SAME
    durable state machine D1/D1R already own -- this is deliberately NOT a
    second continuation state machine. Structural validation (backend
    authority, never LLM say-so -- sec.22) runs first; a structurally
    invalid arc is rejected before touching persistence at all. The
    arc-shaped turn sequence is then projected into the exact
    DialogueSplitPlan/DialogueSegment shape materialize_dialogue_continuation
    already accepts, so plan/segment creation, idempotency, and
    Episode-runtime feasibility all reuse that one unmodified function.
    The richer arc content is attached to the SAME plan row afterward, under
    a clearly namespaced "dialogue_arc" key inside the plan's existing
    allocation_json evidence field -- additive, no new column, no migration,
    never overwriting or being read as the pre-existing runtime-allocation
    evidence already stored there.
    """
    errors = validate_dialogue_arc_structure(arc_plan)
    if errors:
        raise DialogueContinuationError("DIALOGUE_ARC_STRUCTURALLY_INVALID: " + "; ".join(errors))

    # LF2-R4T-F14-Q3: a full silent/reaction segment (is_silent=True) has no
    # turns of its own -- source_turn_order/speaker_key carry forward the
    # last real turn's values (continuity bookkeeping only, never implying
    # that speaker is speaking); text stays "".
    segments_list: list[DialogueSegment] = []
    last_turn_order = 0
    last_speaker_key = ""
    for segment in arc_plan.segments:
        if segment.turns:
            last_turn_order = segment.turns[-1].order
            last_speaker_key = segment.turns[-1].speaker_key
        last_turn = segment.turns[-1] if segment.turns else None
        segments_list.append(
            DialogueSegment(
                continuation_id=arc_plan.continuation_id,
                source_turn_order=last_turn_order,
                segment_index=segment.segment_index,
                segment_count=segment.segment_count,
                speaker_key=last_speaker_key,
                text="\n".join(turn.text for turn in segment.turns) if segment.turns else "",
                is_final=segment.is_final,
                estimated_speech_sec=segment.estimated_speech_sec,
                is_silent=segment.is_silent,
                utterance_state=(last_turn.utterance_state if last_turn else "COMPLETE"),
                interrupts_turn_order=(last_turn.interrupts_turn_order if last_turn else None),
                boundary_hint=(last_turn.boundary_hint if last_turn else None),
            )
        )
    segments = tuple(segments_list)
    split_plan = DialogueSplitPlan.from_segments(
        source_text="\n".join(turn.text for turn in arc_plan.turns),
        effective_new_footage_sec=arc_plan.estimated_total_runtime_sec,
        segments=segments,
    )
    record = materialize_dialogue_continuation(
        session,
        project_id=project_id,
        episode_id=episode_id,
        beat_id=beat_id,
        dramatic_unit_id=dramatic_unit_id,
        split_plan=split_plan,
        accepted_clip_count=accepted_clip_count,
        beat_max_clip_budget=beat_max_clip_budget,
        existing_expansion_count=existing_expansion_count,
    )
    # The generic continuation row stores one speaker for ordinary D1 lines.
    # Arc rows must additionally preserve the complete ordered speaker shape
    # of this segment so a later Clip cannot infer handoff authority from the
    # final speaker alone.
    segment_rows = {
        row.segment_index: row
        for row in session.scalars(
            select(DialogueContinuationSegmentRecord).where(
                DialogueContinuationSegmentRecord.plan_id == record.id
            )
        )
    }
    for arc_segment in arc_plan.segments:
        row = segment_rows.get(arc_segment.segment_index)
        if row is None:
            raise DialogueContinuationError("DIALOGUE_ARC_SEGMENT_ROW_MISSING")
        row.speaker_sequence_json = [
            {
                "order": turn.order,
                "speaker_key": turn.speaker_key,
                "utterance_state": turn.utterance_state,
                "interrupts_turn_order": turn.interrupts_turn_order,
                "boundary_hint": (
                    turn.boundary_hint.model_dump(mode="json")
                    if turn.boundary_hint is not None
                    else None
                ),
            }
            for turn in arc_segment.turns
        ] or [{"speaker_key": arc_segment.turns[-1].speaker_key if arc_segment.turns else last_speaker_key}]
    session.flush()
    # Idempotent by construction: materialize_dialogue_continuation already
    # returns the EXISTING record (unmodified) on a retry against the same
    # continuation_id, so this block only ever runs once, on first creation.
    allocation = dict(record.allocation_json or {})
    if "dialogue_arc" not in allocation:
        allocation["dialogue_arc"] = arc_plan.model_dump(mode="json")
        record.allocation_json = allocation
        session.flush()
    return record


def arc_segment_content(
    plan: DialogueContinuationPlanRecord, segment_index: int
) -> dict[str, Any] | None:
    """Return this segment's rich DialogueArc content (turns + creative
    intent), or None when the plan carries no arc data (a plain D1/D1R
    single-line continuation) -- callers must fall back to the segment
    record's own single-turn fields in that case."""
    arc = (plan.allocation_json or {}).get("dialogue_arc")
    if not isinstance(arc, dict):
        return None
    for segment in arc.get("segments") or ():
        if isinstance(segment, dict) and segment.get("segment_index") == segment_index:
            return segment
    return None


def current_continuation_segment(
    session: Session, plan: DialogueContinuationPlanRecord
) -> DialogueContinuationSegmentRecord:
    if plan.current_segment_index < 1 or plan.current_segment_index > plan.segment_count:
        raise DialogueContinuationError(
            f"DIALOGUE_CONTINUATION_INDEX_OUT_OF_RANGE: index {plan.current_segment_index} not in [1, {plan.segment_count}]"
        )
    segment = session.scalar(
        select(DialogueContinuationSegmentRecord).where(
            DialogueContinuationSegmentRecord.plan_id == plan.id,
            DialogueContinuationSegmentRecord.segment_index == plan.current_segment_index,
        )
    )
    if segment is None:
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_SEGMENT_MISSING")
    if segment.continuation_id != plan.continuation_id:
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_ID_MISMATCH")
    if segment.segment_count != plan.segment_count:
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_SEGMENT_COUNT_MISMATCH")
    expected_sha = hashlib.sha256(segment.dialogue_text.encode("utf-8")).hexdigest()
    if segment.dialogue_sha256 != expected_sha:
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_SHA_MISMATCH")
    return segment


def advance_continuation_after_approval(
    session: Session,
    plan: DialogueContinuationPlanRecord,
    *,
    segment: DialogueContinuationSegmentRecord,
    candidate_id: uuid.UUID,
) -> DialogueContinuationSegmentRecord | None:
    """Advance only from an approved current segment in the same transaction."""

    # LF2-R4T-R3: Handle idempotent approval retries across both final and
    # non-final segments without double-advancing plan.current_segment_index.
    if segment.status == "APPROVED":
        if segment.approved_candidate_id != candidate_id:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_SEGMENT_ALREADY_APPROVED")
        if plan.status == "COMPLETED" or segment.segment_index >= plan.segment_count:
            return None
        return current_continuation_segment(session, plan)

    if segment.segment_index != plan.current_segment_index:
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_OUT_OF_ORDER")
    if segment.status != "CURRENT":
        raise DialogueContinuationError("DIALOGUE_CONTINUATION_SEGMENT_NOT_CURRENT")

    segment.status = "APPROVED"
    segment.approved_candidate_id = candidate_id
    segment.completed_at = datetime.now(UTC).replace(tzinfo=None)
    if segment.segment_index >= plan.segment_count:
        plan.status = "COMPLETED"
        plan.completed_at = datetime.now(UTC).replace(tzinfo=None)
        session.flush()
        return None
    plan.current_segment_index += 1
    next_segment = current_continuation_segment(session, plan)
    next_segment.status = "CURRENT"
    next_segment.previous_canonical_candidate_id = candidate_id
    session.flush()
    return next_segment


def find_active_continuation_plan(
    session: Session,
    *,
    beat_id: uuid.UUID | None = None,
    episode_id: uuid.UUID | None = None,
    continuation_id: str | None = None,
) -> DialogueContinuationPlanRecord | None:
    """Deterministically discover the relevant ACTIVE continuation plan.

    Rejects ambiguous or multiple active plans rather than guessing via
    latest row or candidate heuristic.
    """
    stmt = select(DialogueContinuationPlanRecord).where(
        DialogueContinuationPlanRecord.status == "ACTIVE"
    )
    if continuation_id is not None:
        stmt = stmt.where(DialogueContinuationPlanRecord.continuation_id == continuation_id)
    if beat_id is not None:
        stmt = stmt.where(DialogueContinuationPlanRecord.beat_id == beat_id)
    if episode_id is not None:
        stmt = stmt.where(DialogueContinuationPlanRecord.episode_id == episode_id)

    plans = list(session.scalars(stmt).all())
    if not plans:
        return None
    if len(plans) > 1:
        raise DialogueContinuationError(
            f"MULTIPLE_ACTIVE_CONTINUATION_PLANS: found {len(plans)} active plans for scope"
        )
    return plans[0]


def continuation_dialogue_payload(
    segment: DialogueContinuationSegmentRecord,
) -> dict[str, Any]:
    """Return exact text for the current ClipSpec, never a regenerated paraphrase."""

    first_speaker = (segment.speaker_sequence_json or [None])[0]
    metadata = first_speaker if isinstance(first_speaker, dict) else {}
    return {
        "order": 1,
        "speaker_key": metadata.get("speaker_key", first_speaker),
        "text": segment.dialogue_text,
        "line_id": None,
        "delivery": [],
        "speech_rate": metadata.get("speech_rate"),
        "continuation_id": segment.continuation_id,
        "segment_index": segment.segment_index,
        "segment_count": segment.segment_count,
        "dialogue_sha256": segment.dialogue_sha256,
        "utterance_state": metadata.get("utterance_state", "COMPLETE"),
        "interrupts_turn_order": metadata.get("interrupts_turn_order"),
        "boundary_hint": metadata.get("boundary_hint"),
    }


def continuation_dialogue_turns(
    segment: DialogueContinuationSegmentRecord,
    *,
    plan: DialogueContinuationPlanRecord | None = None,
) -> tuple[dict[str, Any], ...]:
    """LF2-R4T-F14-D2: return this segment's exact ordered turns -- one turn
    for a plain D1/D1R single-line continuation (identical shape to
    continuation_dialogue_payload, unchanged), or the full multi-turn
    sequence for a DialogueArc segment when ``plan`` carries arc content.
    Exact text only, never a regenerated paraphrase; each turn appears
    exactly once (sec.29)."""
    arc_segment = arc_segment_content(plan, segment.segment_index) if plan is not None else None
    if arc_segment is None:
        payload = continuation_dialogue_payload(segment)
        return (payload,)
    turns = arc_segment.get("turns") or ()
    return tuple(
        {
            "order": index,
            "speaker_key": turn.get("speaker_key"),
            "text": turn.get("text"),
            "speech_rate": turn.get("speech_rate"),
            "line_id": None,
            "delivery": [],
            "subtext": turn.get("subtext") or "",
            "performance_intent": turn.get("performance_intent") or "",
            "utterance_state": turn.get("utterance_state") or "COMPLETE",
            "interrupts_turn_order": turn.get("interrupts_turn_order"),
            "boundary_hint": turn.get("boundary_hint"),
            "continuation_id": segment.continuation_id,
            "segment_index": segment.segment_index,
            "segment_count": segment.segment_count,
            "dialogue_sha256": segment.dialogue_sha256,
        }
        for index, turn in enumerate(turns, 1)
        if isinstance(turn, dict)
    )


def materialize_next_continuation_clip(
    session: Session,
    *,
    current_clip: Clip,
    segment: DialogueContinuationSegmentRecord,
) -> Clip:
    """Create the next real Clip only after the previous segment is approved."""
    existing = session.scalar(
        select(Clip).where(
            Clip.episode_id == current_clip.episode_id,
            Clip.clip_index == current_clip.clip_index + 1,
        )
    )
    if existing is not None:
        if existing.previous_canonical_clip_id != current_clip.id:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_SCOPE_MISMATCH")
        if (
            existing.act_id != current_clip.act_id
            or existing.scene_id != current_clip.scene_id
            or existing.beat_id != current_clip.beat_id
        ):
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_STORY_POSITION_MISMATCH")
        if segment.clip_id is not None and segment.clip_id != existing.id:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_SEGMENT_ALREADY_LINKED")
        if session.scalar(select(Candidate.id).where(Candidate.clip_id == existing.id).limit(1)) is not None:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_RECONCILIATION_HAS_CANDIDATE_HISTORY")
        if existing.status is ClipStatus.ACCEPTED or existing.canonical_candidate_id is not None:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_RECONCILIATION_COMPLETED_TARGET")
    plan = session.get(DialogueContinuationPlanRecord, segment.plan_id)
    turns = continuation_dialogue_turns(segment, plan=plan)
    # LF2-R4T-F15-G: derive THIS segment's expected ending fresh from its own
    # turns -- never copy the previous Clip's stored ending (sections 6/13).
    canonical_candidate = current_clip.canonical_candidate
    bindings_payload = (
        (canonical_candidate.clip_spec_json or {}).get("bindings", [])
        if canonical_candidate is not None
        else []
    )
    try:
        from h3_studio.production.speaker_binding import SpeakerBinding

        resolved_bindings = tuple(SpeakerBinding.model_validate(item) for item in bindings_payload)
    except Exception:
        resolved_bindings = ()
    from h3_studio.production.ending_state import build_segment_expected_ending_state

    segment_ending_state = build_segment_expected_ending_state(
        turns,
        is_final_segment=segment.segment_index >= segment.segment_count,
        bindings=resolved_bindings,
    )
    authority_snapshot = {
        "dialogue_continuation": continuation_dialogue_payload(segment),
        "dialogue_continuation_turns": list(turns),
        "continuation_id": segment.continuation_id,
        "segment_index": segment.segment_index,
        "segment_count": segment.segment_count,
    }
    expected_first = turns[0]["speaker_key"] if turns else continuation_dialogue_payload(segment)["speaker_key"]
    expected_last = turns[-1]["speaker_key"] if turns else continuation_dialogue_payload(segment)["speaker_key"]
    if existing is not None:
        expected = {
            "expected_ending_state_json": segment_ending_state,
            "planning_snapshot_json": authority_snapshot,
            "expected_first_speaker": expected_first,
            "expected_last_speaker": expected_last,
        }
        present = {
            key: getattr(existing, key)
            for key in expected
            if getattr(existing, key) not in (None, {}, "")
        }
        conflicts = {key for key, value in present.items() if value != expected[key]}
        if conflicts:
            raise DialogueContinuationError("DIALOGUE_CONTINUATION_AUTHORITY_CONFLICT")
        for key, value in expected.items():
            if getattr(existing, key) in (None, {}, ""):
                setattr(existing, key, value)
        segment.clip_id = existing.id
        return existing
    next_clip = Clip(
        episode_id=current_clip.episode_id,
        act_id=current_clip.act_id,
        scene_id=current_clip.scene_id,
        beat_id=current_clip.beat_id,
        clip_index=current_clip.clip_index + 1,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip_id=current_clip.id,
        purpose="Continue the exact dialogue continuation segment without changing the dramatic unit.",
        expected_ending_state_json=segment_ending_state,
        planning_snapshot_json=authority_snapshot,
        expected_first_speaker=expected_first,
        expected_last_speaker=expected_last,
    )
    session.add(next_clip)
    session.flush()
    segment.clip_id = next_clip.id
    return next_clip


__all__ = [
    "DialogueContinuationError",
    "advance_continuation_after_approval",
    "arc_segment_content",
    "continuation_dialogue_payload",
    "continuation_dialogue_turns",
    "current_continuation_segment",
    "find_active_continuation_plan",
    "materialize_dialogue_arc",
    "materialize_dialogue_continuation",
    "materialize_next_continuation_clip",
]
