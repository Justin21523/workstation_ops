"""Deterministic pacing contracts for production story progression."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from h3_studio.story.structured_events import normalize_beat_events

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

SCHEMA_VERSION = "r4s-v1"
SCHEDULE_VERSION = "r4t-f7-schedule-v1"


def active_continuation_obligation_for_beat(session: Session | None, beat_id: object) -> bool:
    """LF2-R4T-F14-Q3: the ONE place "is there an active DialogueArc/D1
    continuation obligation for this Beat" is queried. Both
    ``StoryExecutionAuthority.beat_plan``'s EXIT decision and
    ``BeatRuntimeEnvelope``'s ``continuation_obligation_pending`` evidence
    field must consume this exact result -- two independent
    reimplementations of this query were the risk this closes (they could
    silently drift out of sync over time)."""
    if session is None:
        return False
    from sqlalchemy import select

    from h3_studio.db.models import DialogueContinuationPlanRecord

    return (
        session.scalar(
            select(DialogueContinuationPlanRecord.id).where(
                DialogueContinuationPlanRecord.beat_id == beat_id,
                DialogueContinuationPlanRecord.status == "ACTIVE",
            )
        )
        is not None
    )


def _normalise(value: object) -> str:
    return " ".join(str(value).casefold().split())


def _unique_events(values: Iterable[object]) -> tuple[str, ...]:
    result: dict[str, str] = {}
    for value in values:
        text = str(value).strip()
        if text:
            result.setdefault(_normalise(text), text)
    return tuple(result.values())


def _event_identity(value: object) -> tuple[str | None, str | None]:
    """Return the stable ID and readable title from an observed event.

    Actual-ending evidence from older Candidates stored strings, while newer
    review clients store structured ``{"event_id", "title"}`` records.  The
    resolver must understand both representations without treating a Python
    dict repr as an event identity.
    """
    if isinstance(value, dict):
        event_id = value.get("event_id") or value.get("event_key") or value.get("id")
        title = value.get("title") or value.get("description")
        return (
            str(event_id).strip() if event_id else None,
            str(title).strip() if title else None,
        )
    text = str(value).strip()
    return (text or None, text or None)


def _observed_event_keys(
    values: Iterable[object],
    records: Iterable[dict[str, Any]],
) -> set[str]:
    """Normalize observed event IDs/titles to the authored event IDs."""
    by_id = {str(item["event_id"]): str(item["event_id"]) for item in records}
    by_title = {_normalise(item["title"]): str(item["event_id"]) for item in records}
    result: set[str] = set()
    for value in values:
        event_id, title = _event_identity(value)
        if event_id and event_id in by_id:
            result.add(by_id[event_id])
        elif title and _normalise(title) in by_title:
            result.add(by_title[_normalise(title)])
        elif event_id and _normalise(event_id) in by_title:
            result.add(by_title[_normalise(event_id)])
    return result


def approved_actual_events(clips: Iterable[Any], beat_id: object) -> tuple[str, ...]:
    """Collect event observations from approved actual ending evidence only."""

    events: list[object] = []
    for clip in clips:
        status = getattr(clip, "status", None)
        if getattr(status, "value", status) != "ACCEPTED":
            continue
        if str(getattr(clip, "beat_id", "")) != str(beat_id):
            continue
        ending = getattr(clip, "actual_ending_state_json", None)
        if isinstance(ending, dict):
            for event in ending.get("completed_events", []):
                event_id, title = _event_identity(event)
                events.append(event_id or title or event)
            # Newer evidence stores the stable IDs separately.  Prefer the
            # IDs, but retain legacy titles above for old immutable clips.
            events.extend(ending.get("completed_event_ids", []))
    return _unique_events(events)


@dataclass(frozen=True, slots=True)
class BeatExecutionPlan:
    schema_version: str
    beat_id: str
    min_clip_budget: int
    target_clip_budget: int
    max_clip_budget: int
    exit_condition: str
    accepted_clip_count: int
    beat_clip_number: int
    required_events: tuple[str, ...]
    required_events_satisfied: tuple[str, ...]
    required_events_remaining: tuple[str, ...]
    required_event_ids_satisfied: tuple[str, ...]
    required_event_ids_remaining: tuple[str, ...]
    exit_condition_met_by_actual_evidence: bool
    exit_eligible: bool
    status: str
    codes: tuple[str, ...]
    allowed_events_this_clip: tuple[str, ...] = ()
    reserved_events_for_future_clips: tuple[str, ...] = ()
    dramatic_unit: str = ""
    bridge_allowed: bool = False
    required_event_records: tuple[dict[str, Any], ...] = ()
    # IDs are the authoritative wire values.  The title tuples remain as a
    # compatibility/readability projection for older ClipSpec snapshots.
    required_event_ids: tuple[str, ...] = ()
    required_event_titles: tuple[str, ...] = ()
    allowed_event_ids_this_clip: tuple[str, ...] = ()
    reserved_event_ids_for_future_clips: tuple[str, ...] = ()
    exit_intent: str = ""
    schedule_version: str = SCHEDULE_VERSION
    scheduled_units: tuple[dict[str, Any], ...] = ()
    current_scheduled_unit: dict[str, Any] | None = None
    remaining_scheduled_units: tuple[dict[str, Any], ...] = ()
    recently_completed_unit_ids: tuple[str, ...] = ()
    do_not_repeat_unit_ids: tuple[str, ...] = ()
    # LF2-R4T-F13: backend-authoritative schedule-position contract. The LLM
    # never chooses this -- it is derived purely from allowed_event_ids_this_clip
    # (empty => BRIDGE, non-empty => ADVANCE) and the current scheduled unit's
    # own exit_allowed flag (=> EXIT takes precedence). Distinct from the
    # LLM-authored ClipSpec.clip_mode (ACTION/BRIDGE/HOLD/TRANSITION), which
    # remains creative prose framing, not schedule authority.
    current_progression_mode: str = "ADVANCE"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# The production contract uses the more explicit name.  Keep the original
# plan name because it is already persisted in R4 snapshots and imported by
# older callers.
BeatExecutionSchedule = BeatExecutionPlan


def build_beat_execution_schedule(
    beat: Any,
    *,
    accepted_clip_count: int,
    actual_events: Iterable[object],
    actual_exit_condition_met: bool = False,
) -> BeatExecutionSchedule:
    """Build the deterministic schedule consumed by the next target."""
    return build_beat_execution_plan(
        beat,
        accepted_clip_count=accepted_clip_count,
        actual_events=actual_events,
        actual_exit_condition_met=actual_exit_condition_met,
    )


def build_beat_execution_plan(
    beat: Any,
    *,
    accepted_clip_count: int,
    actual_events: Iterable[object],
    actual_exit_condition_met: bool = False,
) -> BeatExecutionPlan:
    """Build the backend-owned state for the next production unit."""

    stored_events = [
        {
            "event_id": event.event_key,
            "title": event.title,
            "description": event.description or event.title,
        }
        for event in getattr(beat, "events", ())
        if getattr(event, "is_active", True)
    ]
    required_event_records = normalize_beat_events(
        stored_events or getattr(beat, "required_events_json", []) or []
    )
    required_ids = tuple(str(item["event_id"]) for item in required_event_records)
    required = tuple(str(item["title"]) for item in required_event_records)
    observed = _unique_events(actual_events)
    observed_ids = _observed_event_keys(actual_events, required_event_records)
    observed_keys = {_normalise(item) for item in observed}
    satisfied_records = tuple(
        item
        for item in required_event_records
        if str(item["event_id"]) in observed_ids or _normalise(item["title"]) in observed_keys
    )
    satisfied = tuple(str(item["title"]) for item in satisfied_records)
    satisfied_ids = tuple(str(item["event_id"]) for item in satisfied_records)
    remaining_records = tuple(
        item for item in required_event_records if str(item["event_id"]) not in satisfied_ids
    )
    remaining = tuple(str(item["title"]) for item in remaining_records)
    # LF2-R4T-F12: required_events completing is necessary but not
    # sufficient for exit -- pacing within [min, target, max] is a creative
    # decision, driven only by an explicit exit_condition confirmation, not
    # an implicit checklist short-circuit. See story/progress.py's matching
    # fix for the full rationale (this plan and that promotion decision must
    # agree, or the plan says REPLAN_REQUIRED/EXIT_ELIGIBLE while approval
    # never actually promotes the Beat).
    exit_evidence = bool(actual_exit_condition_met)

    codes: list[str] = []
    # The minimum is an automatic-completion floor.  Actual evidence may
    # satisfy events early, but it cannot move the resolver before min.
    if accepted_clip_count < int(beat.min_clip_budget):
        codes.append("BEAT_UNDER_MIN_BUDGET")
        status = "UNDER_MIN"
        exit_eligible = False
    elif accepted_clip_count >= int(beat.max_clip_budget) and not exit_evidence:
        codes.append("BEAT_REPLAN_REQUIRED")
        status = "REPLAN_REQUIRED"
        exit_eligible = False
    else:
        exit_eligible = exit_evidence
        status = "EXIT_ELIGIBLE" if exit_eligible else "ACTIVE"
        if accepted_clip_count > int(beat.target_clip_budget):
            codes.append("BEAT_OVER_TARGET_WARNING")
            if not exit_eligible:
                status = "OVER_TARGET"

    # LF2-R4T-F13 real-production finding (Clip 8, live Luca episode): using
    # only target_clip_budget here meant the schedule had exactly as many
    # units as the target, so a Beat legitimately running past target (but
    # still within max_clip_budget -- an explicitly allowed pacing decision,
    # not an error; see BEAT_OVER_TARGET_WARNING/"OVER_TARGET" status above)
    # had no fresh unit left once accepted_clip_count reached target: the
    # ordinal clamp kept resolving to the same already-completed last unit
    # forever, permanently deadlocking every further Clip in that Beat with
    # REPEATED_COMPLETED_DRAMATIC_UNIT. Size the schedule to the full
    # legitimate range instead.
    target_slots = max(int(beat.max_clip_budget), int(beat.min_clip_budget), 1)
    schedule_version = _schedule_version(str(beat.id), required_event_records, target_slots)
    units = _build_scheduled_units(
        beat_id=str(beat.id),
        schedule_version=schedule_version,
        target_slots=target_slots,
        roles=_dramatic_roles(target_slots),
        required_event_records=required_event_records,
    )
    # LF2-R4T-F14-D1R: a Beat's static max_clip_budget is no longer a hard
    # schedule cap under C2 runtime-first live authority -- a legitimate
    # active continuation obligation can push accepted_clip_count to/past
    # max_clip_budget. Without this, the next ordinal clamps onto the final
    # (already-completed) authored unit and every further Clip in the Beat
    # permanently deadlocks with REPEATED_COMPLETED_DRAMATIC_UNIT. Extend
    # capacity to exactly cover current approved progress -- never more --
    # and never reuse/relabel an already-completed unit.
    units = extend_scheduled_units_for_progress(
        units,
        beat_id=str(beat.id),
        schedule_version=schedule_version,
        required_length=accepted_clip_count + 1,
    )
    ordinal = min(accepted_clip_count + 1, len(units))
    current_unit = units[ordinal - 1] if units else None
    allocated_ids = tuple(current_unit.get("allowed_event_ids", ())) if current_unit else ()
    allowed_ids = tuple(event_id for event_id in allocated_ids if event_id not in observed_ids)
    if not allowed_ids and remaining_records:
        # LF2-R4T-F12 live-run finding: the static per-ordinal schedule
        # assigns one required event per slot in declared order, but an
        # approval may legitimately satisfy a later-declared event before an
        # earlier one (e.g. the reviewer confirms whichever event the actual
        # rendered content shows, not necessarily the one the schedule
        # expected next). When that leaves this ordinal's originally
        # assigned event already satisfied, its slot would otherwise
        # deadlock permanently -- the static schedule never revisits a
        # passed ordinal, so a skipped event's home slot is gone. Reflow the
        # still-outstanding events across the ordinals that remain instead
        # of leaving allowed_event_ids empty (which reads as "no progress
        # possible" and blocks planning).
        remaining_slots = max(len(units) - ordinal + 1, 1)
        remaining_ids = [str(item["event_id"]) for item in remaining_records]
        chunk_size = max(1, -(-len(remaining_ids) // remaining_slots))
        allowed_ids = tuple(remaining_ids[:chunk_size])
    allowed_records = tuple(
        item for item in required_event_records if str(item["event_id"]) in allowed_ids
    )
    allowed = tuple(str(item["title"]) for item in allowed_records)
    allowed_ids = tuple(str(item["event_id"]) for item in allowed_records)
    reserved_records = tuple(item for item in remaining_records if item not in allowed_records)
    reserved = tuple(str(item["title"]) for item in reserved_records)
    reserved_ids = tuple(str(item["event_id"]) for item in reserved_records)
    if current_unit is not None:
        # The unit identity and dramatic role are stable schedule authority;
        # its event allocation must reflect the reflow above when an earlier
        # event was observed out of order. Keep the structured current-unit
        # view consistent with the flattened IDs in the same plan.
        current_unit = dict(current_unit)
        current_unit["allowed_event_ids"] = list(allowed_ids)
        current_unit["reserved_future_event_ids"] = list(reserved_ids)
    unit = str(current_unit.get("dramatic_role", "BRIDGE")) if current_unit else "EXIT"
    if exit_eligible:
        exit_intent = "EXIT_NOW"
    elif accepted_clip_count < int(beat.min_clip_budget):
        exit_intent = "HOLD_UNTIL_MINIMUM"
    elif accepted_clip_count >= int(beat.target_clip_budget):
        exit_intent = "EXIT_WHEN_AUTHORIZED"
    else:
        exit_intent = "ADVANCE_CURRENT_UNIT"
    if current_unit is not None and bool(current_unit.get("exit_allowed")):
        progression_mode = "EXIT"
    elif allowed_ids:
        progression_mode = "ADVANCE"
    else:
        progression_mode = "BRIDGE"
    return BeatExecutionPlan(
        schema_version=SCHEMA_VERSION,
        beat_id=str(beat.id),
        min_clip_budget=int(beat.min_clip_budget),
        target_clip_budget=int(beat.target_clip_budget),
        max_clip_budget=int(beat.max_clip_budget),
        exit_condition=str(getattr(beat, "exit_condition", "") or ""),
        accepted_clip_count=accepted_clip_count,
        beat_clip_number=accepted_clip_count + 1,
        required_events=required,
        required_events_satisfied=satisfied,
        required_events_remaining=remaining,
        required_event_ids_satisfied=satisfied_ids,
        required_event_ids_remaining=tuple(str(item["event_id"]) for item in remaining_records),
        exit_condition_met_by_actual_evidence=exit_evidence,
        exit_eligible=exit_eligible,
        status=status,
        codes=tuple(codes),
        allowed_events_this_clip=allowed,
        reserved_events_for_future_clips=reserved,
        dramatic_unit=unit,
        bridge_allowed=not bool(allowed),
        required_event_records=required_event_records,
        required_event_ids=required_ids,
        required_event_titles=required,
        allowed_event_ids_this_clip=allowed_ids,
        reserved_event_ids_for_future_clips=reserved_ids,
        exit_intent=exit_intent,
        schedule_version=schedule_version,
        scheduled_units=tuple(units),
        current_scheduled_unit=current_unit,
        remaining_scheduled_units=tuple(units[ordinal:]),
        recently_completed_unit_ids=tuple(
            str(item.get("unit_id")) for item in units[: max(accepted_clip_count, 0)]
        ),
        do_not_repeat_unit_ids=tuple(
            str(item.get("unit_id")) for item in units[: max(accepted_clip_count, 0)]
        ),
        current_progression_mode=progression_mode,
    )


def _dramatic_roles(target_slots: int) -> tuple[str, ...]:
    if target_slots <= 1:
        return ("ESTABLISH_PAYOFF",)
    if target_slots == 2:
        return ("ESTABLISH", "EXIT")
    if target_slots == 3:
        return ("ESTABLISH", "DEVELOP", "EXIT")
    if target_slots == 4:
        return ("ESTABLISH", "DEVELOP", "TURN", "EXIT")
    middle = max(target_slots - 5, 0)
    return (
        "ESTABLISH",
        "DEVELOP",
        *(["ESCALATE"] * middle),
        "TURN",
        "PAYOFF",
        "EXIT",
    )


def _schedule_version(
    beat_id: str,
    records: tuple[dict[str, Any], ...],
    target_slots: int,
) -> str:
    payload = {
        "schema": SCHEDULE_VERSION,
        "beat_id": beat_id,
        "target": target_slots,
        "events": records,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:32]


def _build_scheduled_units(
    *,
    beat_id: str,
    schedule_version: str,
    target_slots: int,
    roles: tuple[str, ...],
    required_event_records: tuple[dict[str, Any], ...],
) -> tuple[dict[str, Any], ...]:
    """Partition authored events once, before the LLM sees the Clip."""
    event_ids = [str(item["event_id"]) for item in required_event_records]
    allocations: list[list[str]] = [[] for _ in range(target_slots)]
    for index, event_id in enumerate(event_ids):
        # Prefer one authored unit per early scheduled slot.  This keeps a
        # two-event Beat from leaving Clip 2 empty merely because its target
        # contains four dramatic slots; surplus events deterministically land
        # in the final slot.
        slot = min(index, target_slots - 1)
        allocations[slot].append(event_id)
    units: list[dict[str, Any]] = []
    for index, role in enumerate(roles, 1):
        allowed = tuple(allocations[index - 1])
        reserved = tuple(event_id for tail in allocations[index:] for event_id in tail)
        units.append(
            {
                "unit_id": f"{beat_id}:unit:{index}",
                "beat_id": beat_id,
                "beat_clip_ordinal": index,
                "schedule_version": schedule_version,
                "dramatic_role": role,
                "allowed_event_ids": list(allowed),
                "reserved_future_event_ids": list(reserved),
                "required_start_state": {"source": "APPROVED_CANONICAL"},
                "expected_end_direction": role,
                "exit_allowed": role == "EXIT",
                "runtime_target_sec": None,
            }
        )
    return tuple(units)


def extend_scheduled_units_for_progress(
    units: tuple[dict[str, Any], ...],
    *,
    beat_id: str,
    schedule_version: str,
    required_length: int,
) -> tuple[dict[str, Any], ...]:
    """Grow schedule capacity to match current approved progress, never more.

    Existing authored units (identity, roles, event allocations) are kept
    unchanged -- this only appends fresh continuation slots when
    ``required_length`` exceeds the current unit count, which happens solely
    when live runtime-first authority (F14-C2) legitimately allows a Beat to
    continue past its authored ``max_clip_budget`` (e.g. an active dialogue
    continuation, F14-D1). Appended units are never exit-eligible -- EXIT
    remains governed only by StoryExecutionAuthority's runtime-first
    decision, never by a unit's static role -- and never carry a required
    event allocation, since those were already assigned across the authored
    schedule. This never manufactures more units than the caller's own
    approved-progress-derived ``required_length`` asks for.
    """
    if required_length <= len(units):
        return units
    extended = list(units)
    for index in range(len(units) + 1, required_length + 1):
        extended.append(
            {
                "unit_id": f"{beat_id}:unit:continuation:{index}",
                "beat_id": beat_id,
                "beat_clip_ordinal": index,
                "schedule_version": schedule_version,
                "dramatic_role": "BRIDGE",
                "allowed_event_ids": [],
                "reserved_future_event_ids": [],
                "required_start_state": {"source": "APPROVED_CANONICAL"},
                "expected_end_direction": "BRIDGE",
                "exit_allowed": False,
                "runtime_target_sec": None,
            }
        )
    return tuple(extended)


def beat_completion_allowed(plan: BeatExecutionPlan) -> bool:
    # LF2-R4T-F14-C2: exit_eligible already implies accepted_clip_count >=
    # min_clip_budget in the legacy static path (build_beat_execution_plan
    # sets exit_eligible=False whenever accepted_clip_count < min_clip_budget,
    # so this was always a no-op redundant check there). Removed the
    # redundant min_clip_budget comparison because, once
    # StoryExecutionAuthority.beat_plan() overrides exit_eligible with the
    # runtime-first LIVE decision, accepted_clip_count is a legacy
    # Clip-count figure that must no longer be able to veto a runtime-first
    # EXIT_ELIGIBLE result -- min-runtime satisfaction is already checked
    # inside the runtime-first decision itself.
    return plan.exit_eligible


def build_runtime_plan(
    *,
    target_runtime_sec: float,
    accepted_effective_runtime_sec: float,
    start_effective_duration_sec: float,
    continuation_effective_duration_sec: float,
    accepted_clip_count: int,
) -> dict[str, Any]:
    """Calculate nearest achievable runtime from verified workflow geometry."""

    if start_effective_duration_sec <= 0 or continuation_effective_duration_sec <= 0:
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")
    upper = max(2, int(target_runtime_sec / continuation_effective_duration_sec) + 3)
    projected = {
        count: start_effective_duration_sec
        + max(count - 1, 0) * continuation_effective_duration_sec
        for count in range(1, upper)
    }
    selected = min(projected, key=lambda count: (abs(projected[count] - target_runtime_sec), count))
    forecast = projected[selected]
    delta = forecast - target_runtime_sec
    return {
        "schema_version": SCHEMA_VERSION,
        "target_runtime_sec": float(target_runtime_sec),
        "accepted_effective_runtime_sec": round(accepted_effective_runtime_sec, 6),
        "remaining_runtime_sec": round(
            max(target_runtime_sec - accepted_effective_runtime_sec, 0), 6
        ),
        "start_effective_duration_sec": round(start_effective_duration_sec, 6),
        "continuation_effective_duration_sec": round(continuation_effective_duration_sec, 6),
        "accepted_clip_count": accepted_clip_count,
        "planned_clip_count": selected,
        "projected_final_runtime_sec": round(forecast, 6),
        "projected_delta_sec": round(delta, 6),
        "pacing_state": "ON_PACE"
        if abs(delta) <= continuation_effective_duration_sec
        else "TOO_FAST"
        if delta < 0
        else "TOO_SLOW",
    }
