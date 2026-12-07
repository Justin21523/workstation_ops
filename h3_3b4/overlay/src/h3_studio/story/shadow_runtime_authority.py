"""LF2-R4T-F14-C1 -- Shadow Runtime Pacing Authority.

Pure, read-only, deterministic evaluation of runtime-first Beat pacing,
computed IN PARALLEL with (never instead of) the existing live
``BeatExecutionPlan`` (``story/pacing_authority.py``). Nothing here writes
to the database, calls the LLM, calls H3, or calls ComfyUI. Nothing here
may be read by ``build_planner_input_payload`` or any other function that
constructs the real Planner/LLM request -- this module exists purely to
produce advisory/telemetry evidence for a future F14-C2 promotion
decision.

Reuses the existing, already-verified runtime geometry
(``story/runtime_budget.py``'s ``EpisodeRuntimeAllocator``/
``_runtime_for_count``) rather than inventing a second duration formula:
START credit applies once, at the Episode level, for the single true
global Clip #1; every other Clip (CONTINUE) contributes only
``continuation_effective_duration_sec`` of *new* Episode runtime, because
its context head overlaps prior approved footage. Per-Beat runtime figures
use continuation-only duration, matching ``simulate_episode_pacing``'s own
established convention.

Static ``min_clip_budget``/``target_clip_budget``/``max_clip_budget``
remain the live authority in C1 -- this module never mutates them and
never influences the live ``BeatExecutionPlan`` result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from h3_studio.story.pacing_authority import (
    BeatExecutionPlan,
    active_continuation_obligation_for_beat,
)
from h3_studio.story.runtime_budget import _runtime_for_count

SCHEMA_VERSION = "r4t-f14-c1-shadow-runtime-v1"

ShadowRecommendation = Literal[
    "CONTINUE",
    "EXIT_ELIGIBLE",
    "EXTENSION_NEEDED",
    "EPISODE_RUNTIME_INFEASIBLE",
]

DivergenceClassification = Literal[
    "LIVE_AND_SHADOW_AGREE_CONTINUE",
    "LIVE_AND_SHADOW_AGREE_EXIT",
    "LIVE_EXIT_SHADOW_CONTINUE",
    "LIVE_CONTINUE_SHADOW_EXIT_ELIGIBLE",
    "SHADOW_EXTENSION_NEEDED",
    "SHADOW_EPISODE_INFEASIBLE",
]


@dataclass(frozen=True, slots=True)
class BeatRuntimeEnvelope:
    """Runtime-first framing of a single Beat's pacing state.

    Every field is derived only from APPROVED canonical data (accepted
    Clips, authored Beat/Episode budgets, and the already-computed live
    ``BeatExecutionPlan``'s required-event/exit-condition evidence).
    Fields this repository cannot currently resolve are represented
    explicitly as ``None`` rather than guessed -- see
    ``continuation_obligation_pending``.
    """

    beat_id: str
    min_runtime_sec: float
    preferred_runtime_sec: float
    soft_max_runtime_sec: float
    # LF2-R4T-F14-Q3: hard_max_runtime_sec is no longer a second copy of
    # soft_max_runtime_sec -- it is the true Episode-feasibility ceiling
    # (approved_runtime_consumed_sec + discretionary_headroom_sec), i.e. how
    # far this Beat could actually extend before threatening
    # future_beats_minimum_reserved_sec. This can legitimately fall BELOW
    # soft_max_runtime_sec when Episode headroom is tight -- no code
    # consumer in this repository assumes soft <= hard monotonicity (this
    # was audited before making this change), but the inversion is never
    # silently swallowed: see runtime_envelope_derivation()'s
    # SOFT_TARGET_EXCEEDS_EPISODE_FEASIBLE_CEILING classification below.
    hard_max_runtime_sec: float
    approved_runtime_consumed_sec: float
    required_events_remaining_count: int
    exit_condition_met: bool
    episode_remaining_runtime_sec: float
    future_beats_minimum_reserved_sec: float
    discretionary_headroom_sec: float
    workflow_role: Literal["START", "CONTINUE"]
    # LF2-R4T-F14-Q3: wired from the same shared query EXIT authority uses
    # (pacing_authority.active_continuation_obligation_for_beat) whenever a
    # session is available; stays None (unavailable, never guessed) when it
    # is not -- e.g. a pure in-memory evaluation with no DB access.
    continuation_obligation_pending: bool | None = None

    @property
    def runtime_envelope_derivation(self) -> dict[str, str]:
        """LF2-R4T-F14-Q3: no field on this envelope is authored-seconds
        precision -- report exactly what each is actually derived from so a
        reader never mistakes a legacy clip-budget conversion for a
        filmmaker-authored duration."""
        return {
            "min_runtime_sec": "LEGACY_CLIP_BUDGET_DERIVED",
            "preferred_runtime_sec": "LEGACY_CLIP_BUDGET_DERIVED",
            "soft_max_runtime_sec": "LEGACY_CLIP_BUDGET_DERIVED",
            "hard_max_runtime_sec": "EPISODE_HEADROOM_DERIVED",
        }

    @property
    def soft_target_exceeds_episode_feasible_ceiling(self) -> bool:
        return self.hard_max_runtime_sec < self.soft_max_runtime_sec

    def exit_evidence_tristate(self) -> dict[str, str]:
        """LF2-R4T-F14-Q3 sec.15/25: every EXIT-relevant dimension reported
        as SATISFIED / UNSATISFIED / NOT_AVAILABLE -- never a fabricated
        SATISFIED for a dimension this repository has no deterministic
        producer for. Uses only already-computed fields; no new evidence
        producer is invented here."""
        return {
            "MIN_RUNTIME": (
                "SATISFIED"
                if self.approved_runtime_consumed_sec >= self.min_runtime_sec
                else "UNSATISFIED"
            ),
            "REQUIRED_EVENTS": (
                "SATISFIED" if self.required_events_remaining_count == 0 else "UNSATISFIED"
            ),
            "BACKEND_EXIT_CONDITION": "SATISFIED" if self.exit_condition_met else "UNSATISFIED",
            "ACTIVE_CONTINUATION_OBLIGATION": (
                "NOT_AVAILABLE"
                if self.continuation_obligation_pending is None
                else ("UNSATISFIED" if self.continuation_obligation_pending else "SATISFIED")
            ),
            # No deterministic producer exists in this repository for these
            # three dimensions today -- reported honestly as unavailable
            # rather than assumed satisfied.
            "RELATIONSHIP_DELTA_COMPLETION": "NOT_AVAILABLE",
            "INFORMATION_TRANSFER_COMPLETION": "NOT_AVAILABLE",
            "STANDALONE_MANDATORY_DIALOGUE_OBLIGATION": "NOT_AVAILABLE",
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "beat_id": self.beat_id,
            "min_runtime_sec": round(self.min_runtime_sec, 6),
            "preferred_runtime_sec": round(self.preferred_runtime_sec, 6),
            "soft_max_runtime_sec": round(self.soft_max_runtime_sec, 6),
            "hard_max_runtime_sec": round(self.hard_max_runtime_sec, 6),
            "approved_runtime_consumed_sec": round(self.approved_runtime_consumed_sec, 6),
            "required_events_remaining_count": self.required_events_remaining_count,
            "exit_condition_met": self.exit_condition_met,
            "episode_remaining_runtime_sec": round(self.episode_remaining_runtime_sec, 6),
            "future_beats_minimum_reserved_sec": round(self.future_beats_minimum_reserved_sec, 6),
            "discretionary_headroom_sec": round(self.discretionary_headroom_sec, 6),
            "workflow_role": self.workflow_role,
            "continuation_obligation_pending": self.continuation_obligation_pending,
            "runtime_envelope_derivation": self.runtime_envelope_derivation,
            "soft_target_exceeds_episode_feasible_ceiling": self.soft_target_exceeds_episode_feasible_ceiling,
            "exit_evidence_tristate": self.exit_evidence_tristate(),
        }


@dataclass(frozen=True, slots=True)
class ShadowSchedulingDecision:
    """The compact, deterministic shadow-authority result for one
    evaluated planning step. Advisory only -- never consumed by any live
    scheduling/exit/continue code path in C1."""

    schema_version: str = field(default=SCHEMA_VERSION)
    episode_id: str = ""
    beat_id: str = ""
    planning_step_clip_index: int = 0
    recommendation: ShadowRecommendation = "CONTINUE"
    reasons: tuple[str, ...] = ()
    envelope: BeatRuntimeEnvelope | None = None
    live_status: str = ""
    live_exit_eligible: bool = False
    live_min_clip_budget: int = 0
    live_target_clip_budget: int = 0
    live_max_clip_budget: int = 0
    live_static_runtime_equivalents_sec: dict[str, float] = field(default_factory=dict)
    approved_clip_count: int = 0
    divergence: DivergenceClassification = "LIVE_AND_SHADOW_AGREE_CONTINUE"
    unsafe_findings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "episode_id": self.episode_id,
            "beat_id": self.beat_id,
            "planning_step_clip_index": self.planning_step_clip_index,
            "recommendation": self.recommendation,
            "reasons": list(self.reasons),
            "envelope": self.envelope.to_dict() if self.envelope is not None else None,
            "live_status": self.live_status,
            "live_exit_eligible": self.live_exit_eligible,
            "live_min_clip_budget": self.live_min_clip_budget,
            "live_target_clip_budget": self.live_target_clip_budget,
            "live_max_clip_budget": self.live_max_clip_budget,
            "live_static_runtime_equivalents_sec": {
                key: round(value, 6) for key, value in self.live_static_runtime_equivalents_sec.items()
            },
            "approved_clip_count": self.approved_clip_count,
            "divergence": self.divergence,
            "unsafe_findings": list(self.unsafe_findings),
        }


def _accepted_clip_count(episode: Any, beat_id: str | None = None) -> int:
    clips = getattr(episode, "clips", ())
    return sum(
        1
        for clip in clips
        if getattr(getattr(clip, "status", None), "value", None) == "ACCEPTED"
        and (beat_id is None or str(getattr(clip, "beat_id", "")) == str(beat_id))
    )


def _episode_accepted_effective_runtime_sec(
    episode: Any, *, start_effective_duration_sec: float, continuation_effective_duration_sec: float
) -> float:
    """The single, correct Episode-wide effective-runtime figure: START
    credit applies once for the global first accepted Clip; every other
    accepted Clip contributes continuation-only new runtime. Reuses
    runtime_budget.py's own verified formula rather than summing raw
    per-Clip media duration (which would double-count each CONTINUE
    Clip's overlapping context head)."""
    total_accepted = _accepted_clip_count(episode)
    return _runtime_for_count(
        total_accepted, start_effective_duration_sec, continuation_effective_duration_sec
    )


def _future_beats_minimum_reserved_sec(
    episode: Any, *, exclude_beat_id: str, continuation_effective_duration_sec: float
) -> float:
    """Sum of min_clip_budget (in seconds, continuation-only geometry --
    matching simulate_episode_pacing's per-Beat convention) across every
    Beat other than the one being evaluated, floored at its own accepted
    count exactly as EpisodeRuntimeAllocator.allocate() already does, so a
    Beat that has already exceeded its authored minimum is not double
    counted as still-owed headroom."""
    total = 0.0
    for act in getattr(episode, "acts", ()):
        for scene in getattr(act, "scenes", ()):
            for beat in getattr(scene, "beats", ()):
                if str(beat.id) == str(exclude_beat_id):
                    continue
                if getattr(beat, "archived_at", None) is not None:
                    continue
                accepted = _accepted_clip_count(episode, str(beat.id))
                floor_clips = max(int(beat.min_clip_budget), accepted)
                total += floor_clips * continuation_effective_duration_sec
    return total


def evaluate_shadow_runtime_authority(
    episode: Any,
    beat: Any,
    *,
    live_plan: BeatExecutionPlan,
    workflow_role: Literal["START", "CONTINUE"],
    start_effective_duration_sec: float,
    continuation_effective_duration_sec: float,
    planning_step_clip_index: int = 0,
    session: Any | None = None,
) -> ShadowSchedulingDecision:
    """Pure function: compute the shadow runtime-first pacing decision for
    the Beat currently being planned. Consumes only already-approved
    canonical data plus the already-computed live BeatExecutionPlan's
    required-event/exit-condition evidence -- never re-derives them
    differently, so the two authorities always agree on WHAT has been
    approved, and can only diverge on the pacing DECISION drawn from it."""

    beat_id = str(beat.id)
    accepted_in_beat = live_plan.accepted_clip_count
    approved_runtime_consumed_sec = accepted_in_beat * continuation_effective_duration_sec

    min_runtime_sec = int(beat.min_clip_budget) * continuation_effective_duration_sec
    preferred_runtime_sec = int(beat.target_clip_budget) * continuation_effective_duration_sec
    # LF2-R4T-F14-Q3: soft_max stays the authored max_clip_budget ceiling
    # ("the normal point where the system should seek exit if obligations
    # are satisfied"). hard_max is computed below, AFTER
    # discretionary_headroom_sec is known, as the true Episode-feasibility
    # ceiling -- see BeatRuntimeEnvelope's hard_max_runtime_sec docstring.
    soft_max_runtime_sec = int(beat.max_clip_budget) * continuation_effective_duration_sec

    episode_accepted_effective_runtime_sec = _episode_accepted_effective_runtime_sec(
        episode,
        start_effective_duration_sec=start_effective_duration_sec,
        continuation_effective_duration_sec=continuation_effective_duration_sec,
    )
    target_runtime_sec = float(episode.target_runtime_sec)
    episode_remaining_runtime_sec = max(target_runtime_sec - episode_accepted_effective_runtime_sec, 0.0)

    future_reserved_sec = _future_beats_minimum_reserved_sec(
        episode,
        exclude_beat_id=beat_id,
        continuation_effective_duration_sec=continuation_effective_duration_sec,
    )
    discretionary_headroom_sec = episode_remaining_runtime_sec - future_reserved_sec
    # LF2-R4T-F14-Q3: the true Episode-feasibility ceiling for THIS Beat --
    # how far it could extend (from what it has already consumed) before
    # eating into other Beats' reserved minimums.
    hard_max_runtime_sec = approved_runtime_consumed_sec + discretionary_headroom_sec

    required_remaining = len(live_plan.required_events_remaining)
    exit_condition_met = live_plan.exit_condition_met_by_actual_evidence
    continuation_obligation_pending = (
        active_continuation_obligation_for_beat(session, beat.id) if session is not None else None
    )

    envelope = BeatRuntimeEnvelope(
        beat_id=beat_id,
        min_runtime_sec=min_runtime_sec,
        preferred_runtime_sec=preferred_runtime_sec,
        soft_max_runtime_sec=soft_max_runtime_sec,
        hard_max_runtime_sec=hard_max_runtime_sec,
        approved_runtime_consumed_sec=approved_runtime_consumed_sec,
        required_events_remaining_count=required_remaining,
        exit_condition_met=exit_condition_met,
        episode_remaining_runtime_sec=episode_remaining_runtime_sec,
        future_beats_minimum_reserved_sec=future_reserved_sec,
        discretionary_headroom_sec=discretionary_headroom_sec,
        workflow_role=workflow_role,
        continuation_obligation_pending=continuation_obligation_pending,
    )

    reasons: list[str] = []
    if envelope.soft_target_exceeds_episode_feasible_ceiling:
        reasons.append(
            "SOFT_TARGET_EXCEEDS_EPISODE_FEASIBLE_CEILING: "
            f"soft_max={soft_max_runtime_sec:.3f}s > hard_max(episode headroom)={hard_max_runtime_sec:.3f}s"
        )

    # sec.11: basic shadow EXIT rule -- backend-owned, deterministic, never
    # LLM-decided. Mirrors (never contradicts) the same required-event and
    # exit-condition evidence the live plan already computed.
    runtime_min_satisfied = approved_runtime_consumed_sec >= min_runtime_sec
    if not runtime_min_satisfied:
        reasons.append(
            f"BEAT_MIN_RUNTIME_NOT_SATISFIED: consumed={approved_runtime_consumed_sec:.3f}s "
            f"< min={min_runtime_sec:.3f}s"
        )
    if required_remaining > 0:
        reasons.append(f"REQUIRED_EVENTS_REMAINING: {required_remaining}")
    if not exit_condition_met:
        reasons.append("BACKEND_EXIT_CONDITION_NOT_CONFIRMED")

    exit_blocked = not runtime_min_satisfied or required_remaining > 0 or not exit_condition_met

    if not exit_blocked:
        recommendation: ShadowRecommendation = "EXIT_ELIGIBLE"
        reasons.append("ALL_EXIT_CONDITIONS_SATISFIED")
    else:
        # sec.12: detect the divergence the static budget alone cannot see
        # -- static pacing may say "stop" (accepted_in_beat >= target/max)
        # while runtime-first authority still believes more approved
        # runtime is required to satisfy the Beat's own minimum or its
        # still-open required events.
        static_would_stop = accepted_in_beat >= int(beat.target_clip_budget)
        needs_more_runtime = not runtime_min_satisfied or required_remaining > 0
        if static_would_stop and needs_more_runtime:
            if discretionary_headroom_sec <= 0:
                recommendation = "EPISODE_RUNTIME_INFEASIBLE"
                reasons.append(
                    "EXTENSION_WOULD_CONSUME_FUTURE_BEAT_MINIMUM: "
                    f"headroom={discretionary_headroom_sec:.3f}s"
                )
            else:
                recommendation = "EXTENSION_NEEDED"
                reasons.append(
                    "STATIC_BUDGET_WOULD_STOP_BUT_RUNTIME_AUTHORITY_NEEDS_MORE: "
                    f"accepted_in_beat={accepted_in_beat} target_clip_budget={beat.target_clip_budget}"
                )
        else:
            recommendation = "CONTINUE"

    live_exit_eligible = bool(live_plan.exit_eligible)
    live_status = live_plan.status

    if recommendation == "EPISODE_RUNTIME_INFEASIBLE":
        divergence: DivergenceClassification = "SHADOW_EPISODE_INFEASIBLE"
    elif recommendation == "EXTENSION_NEEDED":
        divergence = "SHADOW_EXTENSION_NEEDED"
    elif live_exit_eligible and recommendation == "EXIT_ELIGIBLE":
        divergence = "LIVE_AND_SHADOW_AGREE_EXIT"
    elif live_exit_eligible and recommendation == "CONTINUE":
        divergence = "LIVE_EXIT_SHADOW_CONTINUE"
    elif not live_exit_eligible and recommendation == "EXIT_ELIGIBLE":
        divergence = "LIVE_CONTINUE_SHADOW_EXIT_ELIGIBLE"
    else:
        divergence = "LIVE_AND_SHADOW_AGREE_CONTINUE"

    # sec.16: deterministic safety classification -- would FOLLOWING the
    # shadow recommendation have caused a real defect. No second LLM
    # judge; every check below is a pure comparison against already-known
    # evidence.
    unsafe_findings: list[str] = []
    if recommendation == "EXIT_ELIGIBLE":
        if required_remaining > 0:
            unsafe_findings.append("PREMATURE_EXIT_WOULD_LOSE_REQUIRED_EVENT")
        if not exit_condition_met:
            unsafe_findings.append("PREMATURE_EXIT_WOULD_VIOLATE_EXIT_CONDITION")
        if not runtime_min_satisfied:
            unsafe_findings.append("PREMATURE_EXIT_BELOW_BEAT_MINIMUM_RUNTIME")
    if recommendation == "EXTENSION_NEEDED" and discretionary_headroom_sec <= 0:
        unsafe_findings.append("EXTENSION_RECOMMENDED_DESPITE_NO_HEADROOM")
    if (
        recommendation == "CONTINUE"
        and accepted_in_beat >= int(beat.max_clip_budget)
        and required_remaining == 0
        and exit_condition_met
        and runtime_min_satisfied
    ):
        unsafe_findings.append("SHADOW_WOULD_DEADLOCK_AT_MAX_BUDGET_DESPITE_READY_STATE")

    return ShadowSchedulingDecision(
        episode_id=str(episode.id),
        beat_id=beat_id,
        planning_step_clip_index=planning_step_clip_index,
        recommendation=recommendation,
        reasons=tuple(reasons),
        envelope=envelope,
        live_status=live_status,
        live_exit_eligible=live_exit_eligible,
        live_min_clip_budget=int(beat.min_clip_budget),
        live_target_clip_budget=int(beat.target_clip_budget),
        live_max_clip_budget=int(beat.max_clip_budget),
        live_static_runtime_equivalents_sec={
            "min": min_runtime_sec,
            "target": preferred_runtime_sec,
            "max": soft_max_runtime_sec,
        },
        approved_clip_count=accepted_in_beat,
        divergence=divergence,
        unsafe_findings=tuple(unsafe_findings),
    )


__all__ = [
    "SCHEMA_VERSION",
    "BeatRuntimeEnvelope",
    "ShadowSchedulingDecision",
    "evaluate_shadow_runtime_authority",
]
