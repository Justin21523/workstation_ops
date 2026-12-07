"""LF2-R4T-F15-A: episode production feasibility -- a typed VISIBILITY layer.

This module is deliberately NOT a second runtime-allocation authority. Every
number here is either read verbatim from ``EpisodeRuntimeAllocator.allocate``
(``story/runtime_budget.py`` -- the SAME function the real, live production
path calls from ``production/dialogue_continuation.py::materialize_dialogue_
continuation`` when it raises ``DIALOGUE_REPLAN_REQUIRED: EPISODE_RUNTIME_
INFEASIBLE``), or derived by applying that SAME live formula
(``expanded_runtime = start + max(estimated_total_clip_count + segment_count
- 2, 0) * continuation``) with the minimum legally-possible ``segment_count``
(2 -- ``materialize_dialogue_continuation`` itself refuses any split below
that: ``DIALOGUE_CONTINUATION_REQUIRES_SPLIT``). No clip-count arithmetic,
continuation-overlap arithmetic, or reserve-policy decision is reimplemented
here.

``evaluate_shadow_runtime_authority`` (``story/shadow_runtime_authority.py``)
is a SEPARATE, parallel model used by ``StoryExecutionAuthority.beat_plan()``
for Beat-exit eligibility -- it is NOT the function that raises
EPISODE_RUNTIME_INFEASIBLE (a prior diagnostic incorrectly attributed that
error to it; see docs/LF2-R4T-F15-A-ACCEPTANCE-REPORT.md sec.6-7 for the
corrected trace). When this module's report and that shadow model disagree,
the disagreement is surfaced as evidence (``shadow_authority_disagreement``)
-- never silently resolved in either direction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from h3_studio.story.production_expansion_reserve import (
    resolve_production_expansion_reserve_policy,
)
from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator

SCHEMA_VERSION = "r4t-f15a-feasibility-v1"

# The one and only formula for "what would it cost to legally split a
# dialogue line into the minimum number of segments" -- copied verbatim in
# spirit (not reimplemented differently) from
# production/dialogue_continuation.py:82,84. segment_count=2 is the minimum
# any real split can ever be (materialize_dialogue_continuation raises
# DIALOGUE_CONTINUATION_REQUIRES_SPLIT below that), so this represents the
# smallest possible future obligation any Beat could still legitimately
# impose on the schedule.
_MINIMUM_LEGAL_SPLIT_SEGMENT_COUNT = 2

FEASIBLE = "FEASIBLE"
FEASIBLE_TIGHT = "FEASIBLE_TIGHT"
CURRENT_BEAT_EXTENSION_CONSTRAINED = "CURRENT_BEAT_EXTENSION_CONSTRAINED"
HARD_INFEASIBLE = "HARD_INFEASIBLE"


@dataclass(frozen=True, slots=True)
class EpisodeProductionFeasibilityReport:
    schema_version: str
    episode_id: str
    episode_target_runtime_sec: float
    baseline_estimated_total_clip_count: int
    baseline_predicted_final_runtime_sec: float
    baseline_delta_from_target_sec: float
    baseline_runtime_tolerance_sec: float
    baseline_allocator_status: str
    authored_minimum_total_clip_count: int
    authored_target_total_clip_count: int
    authored_maximum_total_clip_count: int
    minimum_legal_split_probe_runtime_sec: float
    minimum_legal_split_probe_exceeds_target: bool
    feasibility_status: str
    reasons: tuple[str, ...]
    per_beat: tuple[dict[str, Any], ...]
    geometry: dict[str, Any]
    evidence_source: str
    # LF2-R4T-F15-C: Production Expansion Reserve fields. hard_runtime_cap_sec
    # is always == episode_target_runtime_sec (kept as a separate, explicitly
    # named field so a reader never has to infer which one is the real
    # ceiling). planning_runtime_target_sec == hard_runtime_cap_sec exactly
    # whenever requested_reserve_clip_count == 0 (every legacy/unconfigured
    # Episode) -- this reproduces pre-F15-C baseline behavior byte-for-byte.
    hard_runtime_cap_sec: float = 0.0
    requested_reserve_clip_count: int = 0
    requested_reserve_sec: float = 0.0
    planning_runtime_target_sec: float = 0.0
    reserve_satisfied: bool = True
    hard_cap_headroom_sec: float = 0.0
    hard_cap_headroom_continuation_clips: float = 0.0
    allocator_raw: dict[str, Any] = field(default_factory=dict)
    shadow_authority_disagreement: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "episode_id": self.episode_id,
            "episode_target_runtime_sec": self.episode_target_runtime_sec,
            "hard_runtime_cap_sec": self.hard_runtime_cap_sec,
            "requested_reserve_clip_count": self.requested_reserve_clip_count,
            "requested_reserve_sec": self.requested_reserve_sec,
            "planning_runtime_target_sec": self.planning_runtime_target_sec,
            "reserve_satisfied": self.reserve_satisfied,
            "hard_cap_headroom_sec": self.hard_cap_headroom_sec,
            "hard_cap_headroom_continuation_clips": self.hard_cap_headroom_continuation_clips,
            "baseline_estimated_total_clip_count": self.baseline_estimated_total_clip_count,
            "baseline_predicted_final_runtime_sec": self.baseline_predicted_final_runtime_sec,
            "baseline_delta_from_target_sec": self.baseline_delta_from_target_sec,
            "baseline_runtime_tolerance_sec": self.baseline_runtime_tolerance_sec,
            "baseline_allocator_status": self.baseline_allocator_status,
            "authored_minimum_total_clip_count": self.authored_minimum_total_clip_count,
            "authored_target_total_clip_count": self.authored_target_total_clip_count,
            "authored_maximum_total_clip_count": self.authored_maximum_total_clip_count,
            "minimum_legal_split_probe_runtime_sec": self.minimum_legal_split_probe_runtime_sec,
            "minimum_legal_split_probe_exceeds_target": self.minimum_legal_split_probe_exceeds_target,
            "feasibility_status": self.feasibility_status,
            "reasons": list(self.reasons),
            "per_beat": list(self.per_beat),
            "geometry": self.geometry,
            "evidence_source": self.evidence_source,
            "allocator_raw": self.allocator_raw,
            "shadow_authority_disagreement": self.shadow_authority_disagreement,
        }


def build_episode_production_feasibility_report(
    episode: Any,
    *,
    start_effective_duration_sec: float,
    continuation_effective_duration_sec: float,
    shadow_authority_recommendation: str | None = None,
) -> EpisodeProductionFeasibilityReport:
    """Pure, read-only. Reuses ``EpisodeRuntimeAllocator.allocate`` verbatim;
    adds no new allocation policy of its own -- only reporting/classification
    on top of its output, plus one probe that reapplies the exact live
    ``dialogue_continuation.py`` formula at the minimum legal split size.

    ``shadow_authority_recommendation``, if supplied, is compared for
    disagreement only -- it never changes ``feasibility_status``. Live
    production authority (``EpisodeRuntimeAllocator``, called from
    ``dialogue_continuation.py``) is the one function whose result this
    report's blocking classifications must match; the shadow model is a
    separate, Beat-exit-eligibility authority with a different job.
    """

    reserve_policy = resolve_production_expansion_reserve_policy(
        episode, continuation_effective_duration_sec=continuation_effective_duration_sec
    )

    allocator = EpisodeRuntimeAllocator()
    baseline = allocator.allocate(
        episode,
        start_effective_duration_sec=start_effective_duration_sec,
        continuation_effective_duration_sec=continuation_effective_duration_sec,
        planning_target_runtime_sec=reserve_policy.planning_runtime_target_sec,
    )

    # "target" here is always the real, unmodified Episode hard cap --
    # LF2-R4T-F15-C never compares feasibility against the reduced planning
    # target (that would make the reserve meaningless); it only changes what
    # the allocator PLANS toward, exactly mirroring
    # production/dialogue_continuation.py's own real behavior.
    target = float(baseline["hard_runtime_cap_sec"])
    est_total = int(baseline["estimated_total_clip_count"])
    predicted = float(baseline["predicted_final_runtime_sec"])
    tolerance = float(baseline["runtime_tolerance_sec"])
    # delta/status below are computed against the hard cap, not the
    # allocator's own internal target_runtime_sec (which may be the reduced
    # planning target) -- so a configured reserve is reflected as REAL
    # hard-cap headroom, not merely "on pace toward a smaller number".
    delta = round(predicted - target, 6)

    hard_cap_headroom_sec = round(target - predicted, 6)
    hard_cap_headroom_continuation_clips = round(
        hard_cap_headroom_sec / continuation_effective_duration_sec, 6
    )
    reserve_satisfied = predicted <= reserve_policy.planning_runtime_target_sec + 1e-9

    # The exact live formula from dialogue_continuation.py:82, applied with
    # the smallest segment_count any real split can ever carry (2), against
    # the reserve-aware baseline's estimated_total_clip_count -- and compared
    # to the real hard cap, exactly as materialize_dialogue_continuation does.
    probe_runtime = start_effective_duration_sec + max(
        est_total + _MINIMUM_LEGAL_SPLIT_SEGMENT_COUNT - 2, 0
    ) * continuation_effective_duration_sec
    probe_exceeds_target = probe_runtime > target

    reasons: list[str] = []
    if not reserve_satisfied:
        reasons.append(
            f"Requested reserve of {reserve_policy.requested_reserve_clip_count} "
            f"continuation Clip(s) ({reserve_policy.requested_reserve_sec:.4f}s) could "
            f"not be fully honored -- authored Beat minimums alone require "
            f"predicted_final_runtime_sec={predicted:.4f}, above "
            f"planning_runtime_target_sec={reserve_policy.planning_runtime_target_sec:.4f}. "
            "Beat minimums are never reduced to force a reserve; this is reported "
            "honestly rather than fabricated."
        )
    if predicted > target:
        status = HARD_INFEASIBLE
        reasons.append(
            "EpisodeRuntimeAllocator's own optimal allocation "
            f"(predicted_final_runtime_sec={predicted:.4f}) already exceeds "
            f"hard_runtime_cap_sec={target:.4f} with zero pending "
            "expansion -- the authored schedule cannot fit under any legal "
            "continuation, not merely a tight one."
        )
    elif probe_exceeds_target:
        status = CURRENT_BEAT_EXTENSION_CONSTRAINED
        reasons.append(
            "Baseline allocation fits the hard cap "
            f"(predicted_final_runtime_sec={predicted:.4f} <= "
            f"hard_runtime_cap_sec={target:.4f}), but the minimum legally possible "
            f"dialogue split (segment_count=2) would push projected runtime to "
            f"{probe_runtime:.4f}, exceeding the hard cap -- this reproduces the "
            "real DIALOGUE_REPLAN_REQUIRED: EPISODE_RUNTIME_INFEASIBLE "
            "condition exactly (production/dialogue_continuation.py:82-85)."
        )
    elif abs(delta) <= tolerance:
        status = FEASIBLE_TIGHT
        reasons.append(
            f"Baseline allocation is within the allocator's own tolerance "
            f"band (delta_from_target_sec={delta:.4f}, "
            f"tolerance_sec={tolerance:.4f}) -- fits today, but has little to "
            "no discretionary headroom for any further expansion beyond the "
            "configured reserve."
        )
    else:
        status = FEASIBLE
        reasons.append(
            f"Baseline allocation has real margin against the hard cap "
            f"(delta_from_target_sec={delta:.4f}, tolerance_sec={tolerance:.4f})."
        )

    per_beat: list[dict[str, Any]] = []
    beats = [
        beat
        for act in sorted(episode.acts, key=lambda item: item.sequence_number)
        for scene in sorted(act.scenes, key=lambda item: item.sequence_number)
        for beat in sorted(scene.beats, key=lambda item: item.sequence_number)
        if getattr(beat, "archived_at", None) is None
    ]
    beat_allocations = (baseline.get("allocation") or {}).get("beats") or {}
    for beat in beats:
        allocated = int((beat_allocations.get(str(beat.id)) or {}).get("allocated_clip_count", 0))
        per_beat.append(
            {
                "beat_id": str(beat.id),
                "title": beat.title,
                "min_clip_budget": int(beat.min_clip_budget),
                "target_clip_budget": int(beat.target_clip_budget),
                "max_clip_budget": int(beat.max_clip_budget),
                "allocated_clip_count": allocated,
                "at_ceiling": allocated >= int(beat.max_clip_budget),
            }
        )

    disagreement: dict[str, Any] | None = None
    if shadow_authority_recommendation is not None:
        shadow_says_infeasible = shadow_authority_recommendation == "EPISODE_RUNTIME_INFEASIBLE"
        report_says_blocking = status in (HARD_INFEASIBLE, CURRENT_BEAT_EXTENSION_CONSTRAINED)
        if shadow_says_infeasible != report_says_blocking:
            disagreement = {
                "shadow_authority_recommendation": shadow_authority_recommendation,
                "feasibility_report_status": status,
                "note": (
                    "story/shadow_runtime_authority.py answers a different "
                    "question (Beat-exit eligibility) using a different "
                    "model (future-beats-minimum-reserved) than "
                    "EpisodeRuntimeAllocator's whole-episode redistribution. "
                    "This disagreement is reported as architecture evidence, "
                    "not resolved by this report -- live /advance blocking "
                    "authority remains whatever the real production call "
                    "chain (dialogue_continuation.py) actually decides."
                ),
            }

    return EpisodeProductionFeasibilityReport(
        schema_version=SCHEMA_VERSION,
        episode_id=str(episode.id),
        episode_target_runtime_sec=target,
        baseline_estimated_total_clip_count=est_total,
        baseline_predicted_final_runtime_sec=predicted,
        baseline_delta_from_target_sec=delta,
        baseline_runtime_tolerance_sec=tolerance,
        baseline_allocator_status=str(baseline.get("status", "")),
        authored_minimum_total_clip_count=int(baseline.get("beat_min_total", 0)),
        authored_target_total_clip_count=int(baseline.get("authored_target_clip_count", 0)),
        authored_maximum_total_clip_count=int(baseline.get("beat_max_total", 0)),
        minimum_legal_split_probe_runtime_sec=round(probe_runtime, 6),
        minimum_legal_split_probe_exceeds_target=probe_exceeds_target,
        feasibility_status=status,
        reasons=tuple(reasons),
        per_beat=tuple(per_beat),
        hard_runtime_cap_sec=reserve_policy.hard_runtime_cap_sec,
        requested_reserve_clip_count=reserve_policy.requested_reserve_clip_count,
        requested_reserve_sec=reserve_policy.requested_reserve_sec,
        planning_runtime_target_sec=reserve_policy.planning_runtime_target_sec,
        reserve_satisfied=reserve_satisfied,
        hard_cap_headroom_sec=hard_cap_headroom_sec,
        hard_cap_headroom_continuation_clips=hard_cap_headroom_continuation_clips,
        geometry={
            "start_effective_duration_sec": start_effective_duration_sec,
            "continuation_effective_duration_sec": continuation_effective_duration_sec,
        },
        evidence_source=(
            "story.runtime_budget.EpisodeRuntimeAllocator.allocate (reused "
            "unmodified) + the exact live probe formula from "
            "production/dialogue_continuation.py:82"
        ),
        allocator_raw=baseline,
        shadow_authority_disagreement=disagreement,
    )


def resolve_runtime_geometry(episode: Any) -> tuple[float, float]:
    """The exact same read + fallback defaults dialogue_continuation.py uses
    (:73-75) -- reused, not reimplemented, so this report can never silently
    diverge from live geometry resolution."""

    geometry = dict((episode.settings_json or {}).get("runtime_geometry") or {})
    start = float(geometry.get("start_effective_duration_sec", 5.166667))
    continuation = float(geometry.get("continuation_effective_duration_sec", 4.25))
    return start, continuation


def feasibility_semantic_fingerprint(
    report: EpisodeProductionFeasibilityReport,
    *,
    current_beat_id: str | None,
    current_canonical_clip_id: str | None,
) -> str:
    """LF2-R4T-F15-B: one deterministic identity for "this exact feasibility
    decision" -- same semantic report + same current authority IDs -> same
    hash, always; a real decision change (different allocator output,
    different feasibility_status, different current Beat/canonical Clip) ->
    a different hash. Deliberately excludes volatile fields (timestamps) and
    reuses the one shared fingerprint convention
    (production/semantic_hash.py), never a second private algorithm.
    """
    from h3_studio.production.semantic_hash import canonical_fingerprint

    identifiers = {
        "schema_version": report.schema_version,
        "episode_id": report.episode_id,
        "current_beat_id": current_beat_id,
        "current_canonical_clip_id": current_canonical_clip_id,
        "episode_target_runtime_sec": report.episode_target_runtime_sec,
        "geometry": report.geometry,
        "baseline_estimated_total_clip_count": report.baseline_estimated_total_clip_count,
        "baseline_predicted_final_runtime_sec": report.baseline_predicted_final_runtime_sec,
        "minimum_legal_split_probe_runtime_sec": report.minimum_legal_split_probe_runtime_sec,
        "minimum_legal_split_probe_exceeds_target": report.minimum_legal_split_probe_exceeds_target,
        "feasibility_status": report.feasibility_status,
    }
    return canonical_fingerprint(identifiers)


__all__ = [
    "CURRENT_BEAT_EXTENSION_CONSTRAINED",
    "FEASIBLE",
    "FEASIBLE_TIGHT",
    "HARD_INFEASIBLE",
    "SCHEMA_VERSION",
    "EpisodeProductionFeasibilityReport",
    "build_episode_production_feasibility_report",
    "feasibility_semantic_fingerprint",
    "resolve_runtime_geometry",
]
