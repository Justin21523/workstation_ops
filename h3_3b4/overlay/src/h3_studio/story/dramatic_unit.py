"""F8 Sections 16, 17, 18, 19 — Dramatic unit authority and beat exit policy.

DramaticUnitExecutionContract:
  Immutable planning contract for one scheduled dramatic unit within a Beat.
  The Local LLM plans the CURRENT dramatic unit only; it MUST NOT consume
  future units.

BeatExitPolicy:
  Deterministic beat-exit decision with:
    - hard minimum floor (cannot exit before min)
    - target-driven normal exit
    - max anti-stall boundary
    - evidence-gated early exit (requires human-confirmed actual events)
    - episode runtime redistribution support

QualityGate:
  Structural signals for micro-action filler detection.
  LLM may assist as advisory but is NOT sole authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from h3_studio.domain.enums import DramaticUnitRole

# ---------------------------------------------------------------------------
# DramaticUnitExecutionContract (Section 16)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DramaticUnitExecutionContract:
    """Immutable planning contract for one slot within a Beat schedule.

    Fields are deliberately generic.  Entity references use keys, not names.
    """

    unit_id: str
    unit_type: DramaticUnitRole
    beat_id: str
    beat_clip_ordinal: int              # 1-based ordinal within the Beat
    schedule_version: str

    # Objective and intent
    objective: str = ""
    dramatic_function: str = ""

    # Event allocation
    allowed_required_event_ids: tuple[str, ...] = ()
    reserved_future_event_ids: tuple[str, ...] = ()
    do_not_repeat_unit_ids: tuple[str, ...] = ()

    # State expectations
    entry_state_requirement: str = "APPROVED_CANONICAL"
    expected_direction: str = ""        # where this unit should move dramatically
    expected_relationship_transition: str = ""

    # Runtime
    target_runtime_sec: float | None = None
    target_clip_count: int = 1

    # Exit criteria
    exit_allowed: bool = False
    exit_criteria: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "unit_type": self.unit_type.value,
            "beat_id": self.beat_id,
            "beat_clip_ordinal": self.beat_clip_ordinal,
            "schedule_version": self.schedule_version,
            "objective": self.objective,
            "dramatic_function": self.dramatic_function,
            "allowed_required_event_ids": list(self.allowed_required_event_ids),
            "reserved_future_event_ids": list(self.reserved_future_event_ids),
            "do_not_repeat_unit_ids": list(self.do_not_repeat_unit_ids),
            "entry_state_requirement": self.entry_state_requirement,
            "expected_direction": self.expected_direction,
            "expected_relationship_transition": self.expected_relationship_transition,
            "target_runtime_sec": self.target_runtime_sec,
            "target_clip_count": self.target_clip_count,
            "exit_allowed": self.exit_allowed,
            "exit_criteria": self.exit_criteria,
        }

    @classmethod
    def from_scheduled_unit(
        cls, unit_dict: dict[str, Any], *, schedule_version: str
    ) -> DramaticUnitExecutionContract:
        """Build from the dict produced by pacing_authority._build_scheduled_units."""
        role_str = str(unit_dict.get("dramatic_role") or "BRIDGE")
        try:
            role = DramaticUnitRole(role_str)
        except ValueError:
            role = DramaticUnitRole.BRIDGE
        return cls(
            unit_id=str(unit_dict.get("unit_id") or ""),
            unit_type=role,
            beat_id=str(unit_dict.get("beat_id") or ""),
            beat_clip_ordinal=int(unit_dict.get("beat_clip_ordinal") or 1),
            schedule_version=schedule_version,
            allowed_required_event_ids=tuple(
                str(e) for e in (unit_dict.get("allowed_event_ids") or [])
            ),
            reserved_future_event_ids=tuple(
                str(e) for e in (unit_dict.get("reserved_future_event_ids") or [])
            ),
            exit_allowed=bool(unit_dict.get("exit_allowed", False)),
            expected_direction=str(unit_dict.get("expected_end_direction") or ""),
        )


# ---------------------------------------------------------------------------
# Beat exit policy (Sections 18, 19)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BeatExitDecision:
    """Deterministic Beat exit decision.

    before min   → cannot_exit
    at/after min but before target → early exit requires strong evidence
    at target    → allow exit when required conditions are satisfied
    at/after max → REPLAN_REQUIRED (anti-stall)
    """

    accepted_clip_count: int
    min_clip_budget: int
    target_clip_budget: int
    max_clip_budget: int

    # Evidence
    required_events_satisfied: bool
    exit_condition_evidence: bool       # human-confirmed, not just LLM proposal
    human_confirmed_events: tuple[str, ...] = ()

    # Decision
    can_exit: bool = False
    exit_reason: str = ""
    blocking_code: str | None = None
    runtime_delta_clips: int = 0        # how many clips this beat over/under target
    redistribute_to_future: bool = False  # whether episode pool should rebalance

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted_clip_count": self.accepted_clip_count,
            "min_clip_budget": self.min_clip_budget,
            "target_clip_budget": self.target_clip_budget,
            "max_clip_budget": self.max_clip_budget,
            "required_events_satisfied": self.required_events_satisfied,
            "exit_condition_evidence": self.exit_condition_evidence,
            "human_confirmed_events": list(self.human_confirmed_events),
            "can_exit": self.can_exit,
            "exit_reason": self.exit_reason,
            "blocking_code": self.blocking_code,
            "runtime_delta_clips": self.runtime_delta_clips,
            "redistribute_to_future": self.redistribute_to_future,
        }


def evaluate_beat_exit(
    *,
    accepted_clip_count: int,
    min_clip_budget: int,
    target_clip_budget: int,
    max_clip_budget: int,
    required_events_satisfied: bool,
    exit_condition_evidence: bool,
    human_confirmed_events: tuple[str, ...] = (),
) -> BeatExitDecision:
    """Deterministic Beat exit decision.

    LLM saying exit_condition_met=True alone does NOT complete the Beat.
    Only human-confirmed actual evidence satisfies exit_condition_evidence.
    """
    delta = accepted_clip_count - target_clip_budget

    # Before minimum: cannot exit under any circumstances.
    if accepted_clip_count < min_clip_budget:
        return BeatExitDecision(
            accepted_clip_count=accepted_clip_count,
            min_clip_budget=min_clip_budget,
            target_clip_budget=target_clip_budget,
            max_clip_budget=max_clip_budget,
            required_events_satisfied=required_events_satisfied,
            exit_condition_evidence=exit_condition_evidence,
            human_confirmed_events=human_confirmed_events,
            can_exit=False,
            exit_reason="BEAT_UNDER_MIN_BUDGET",
            blocking_code="BEAT_UNDER_MIN_BUDGET",
            runtime_delta_clips=delta,
            redistribute_to_future=False,
        )

    # At or past max: mandatory replan.
    if accepted_clip_count >= max_clip_budget and not exit_condition_evidence:
        return BeatExitDecision(
            accepted_clip_count=accepted_clip_count,
            min_clip_budget=min_clip_budget,
            target_clip_budget=target_clip_budget,
            max_clip_budget=max_clip_budget,
            required_events_satisfied=required_events_satisfied,
            exit_condition_evidence=exit_condition_evidence,
            human_confirmed_events=human_confirmed_events,
            can_exit=False,
            exit_reason="BEAT_REPLAN_REQUIRED",
            blocking_code="BEAT_REPLAN_REQUIRED",
            runtime_delta_clips=delta,
            redistribute_to_future=True,
        )

    # Early exit (at/after min but before target): requires stronger evidence.
    if accepted_clip_count < target_clip_budget:
        if required_events_satisfied and exit_condition_evidence:
            # Strong evidence path: allowed.
            return BeatExitDecision(
                accepted_clip_count=accepted_clip_count,
                min_clip_budget=min_clip_budget,
                target_clip_budget=target_clip_budget,
                max_clip_budget=max_clip_budget,
                required_events_satisfied=required_events_satisfied,
                exit_condition_evidence=exit_condition_evidence,
                human_confirmed_events=human_confirmed_events,
                can_exit=True,
                exit_reason="EARLY_EXIT_STRONG_EVIDENCE",
                runtime_delta_clips=delta,
                redistribute_to_future=True,  # return unused budget to pool
            )
        return BeatExitDecision(
            accepted_clip_count=accepted_clip_count,
            min_clip_budget=min_clip_budget,
            target_clip_budget=target_clip_budget,
            max_clip_budget=max_clip_budget,
            required_events_satisfied=required_events_satisfied,
            exit_condition_evidence=exit_condition_evidence,
            human_confirmed_events=human_confirmed_events,
            can_exit=False,
            exit_reason="EARLY_EXIT_INSUFFICIENT_EVIDENCE",
            runtime_delta_clips=delta,
            redistribute_to_future=False,
        )

    # At or past target: exit when required conditions satisfied.
    can_exit = required_events_satisfied and exit_condition_evidence
    return BeatExitDecision(
        accepted_clip_count=accepted_clip_count,
        min_clip_budget=min_clip_budget,
        target_clip_budget=target_clip_budget,
        max_clip_budget=max_clip_budget,
        required_events_satisfied=required_events_satisfied,
        exit_condition_evidence=exit_condition_evidence,
        human_confirmed_events=human_confirmed_events,
        can_exit=can_exit,
        exit_reason="AT_TARGET_CONDITIONS_SATISFIED" if can_exit else "AT_TARGET_AWAITING_EVIDENCE",
        runtime_delta_clips=delta,
        redistribute_to_future=delta != 0,
    )


# ---------------------------------------------------------------------------
# Quality gate for filler / repetition (Section 17)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FillerDetectionResult:
    """Structural signals used to detect micro-action filler.

    LLM may assist as advisory analysis; it is NOT sole authority.
    """

    blocked: bool
    codes: tuple[str, ...] = ()
    advisory: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocked": self.blocked,
            "codes": list(self.codes),
            "advisory": self.advisory,
        }


def detect_filler_before_planning(
    *,
    recent_approved_actions: list[str],
    recent_approved_endings: list[str],
    recent_approved_dialogue_fragments: list[str],
    proposed_action: str,
    proposed_dialogue: str,
    current_dramatic_unit: DramaticUnitRole | str,
    remaining_required_event_ids: tuple[str, ...] = (),
    future_reserved_event_ids: tuple[str, ...] = (),
) -> FillerDetectionResult:
    """Deterministic structural filler detection.

    Uses string normalization and overlap checks.
    LLM advisory analysis may be added later but is not yet authoritative.
    """
    codes: list[str] = []

    def _norm(text: str) -> str:
        return " ".join(text.casefold().split())

    proposed_action_norm = _norm(proposed_action)
    proposed_dialogue_norm = _norm(proposed_dialogue)

    # Check action repetition.
    for recent in recent_approved_actions[-3:]:
        if proposed_action_norm and proposed_action_norm == _norm(recent):
            codes.append("FILLER_SAME_ACTION_AS_RECENT")
            break

    # Check dialogue repetition (exact normalized match).
    for frag in recent_approved_dialogue_fragments[-3:]:
        if proposed_dialogue_norm and proposed_dialogue_norm == _norm(frag):
            codes.append("FILLER_SAME_DIALOGUE_AS_RECENT")
            break

    # Check if proposal is consuming a FUTURE event.
    # This is advisory only since we can't parse LLM output perfectly.
    # The pacing_authority schedule is the authoritative allocation.

    return FillerDetectionResult(
        blocked=bool(codes),
        codes=tuple(codes),
        advisory=(
            f"Filler detection blocked on: {', '.join(codes)}" if codes else ""
        ),
    )
