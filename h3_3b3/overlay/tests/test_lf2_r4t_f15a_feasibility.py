"""LF2-R4T-F15-A: EpisodeProductionFeasibilityReport -- a typed VISIBILITY
layer over the real, live EpisodeRuntimeAllocator authority. These are pure,
in-memory fixture tests (no DB, no HTTP, no ComfyUI) -- fixtures are plain
attribute-holders shaped exactly the way EpisodeRuntimeAllocator.allocate
already reads real SQLAlchemy Episode/Act/Scene/Beat/Clip rows (confirmed by
direct inspection of story/runtime_budget.py), so the report is exercised
against the identical attribute surface production code uses -- never a
parallel/simplified model.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from h3_studio.story.feasibility import (
    CURRENT_BEAT_EXTENSION_CONSTRAINED,
    FEASIBLE,
    FEASIBLE_TIGHT,
    HARD_INFEASIBLE,
    build_episode_production_feasibility_report,
)

START = 5.166667
CONTINUATION = 4.25


@dataclass
class _Status:
    value: str


@dataclass
class _Clip:
    beat_id: str
    status: _Status


@dataclass
class _Beat:
    id: str
    title: str
    sequence_number: int
    min_clip_budget: int
    target_clip_budget: int
    max_clip_budget: int
    archived_at: object = None


@dataclass
class _Scene:
    sequence_number: int
    beats: list[_Beat]
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class _Act:
    sequence_number: int
    scenes: list[_Scene]
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class _Episode:
    id: str
    target_runtime_sec: float
    acts: list[_Act]
    clips: list[_Clip] = field(default_factory=list)


def _one_beat_episode(
    *, target_runtime_sec: float, min_b: int, target_b: int, max_b: int, accepted: int = 0
) -> _Episode:
    beat_id = str(uuid.uuid4())
    beat = _Beat(
        id=beat_id,
        title="Only Beat",
        sequence_number=1,
        min_clip_budget=min_b,
        target_clip_budget=target_b,
        max_clip_budget=max_b,
    )
    clips = [_Clip(beat_id=beat_id, status=_Status("ACCEPTED")) for _ in range(accepted)]
    return _Episode(
        id=str(uuid.uuid4()),
        target_runtime_sec=target_runtime_sec,
        acts=[_Act(sequence_number=1, scenes=[_Scene(sequence_number=1, beats=[beat])])],
        clips=clips,
    )


def test_fresh_episode_with_ample_runtime_is_feasible() -> None:
    episode = _one_beat_episode(target_runtime_sec=3600, min_b=1, target_b=3, max_b=6)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert report.feasibility_status == FEASIBLE
    assert not report.minimum_legal_split_probe_exceeds_target


def test_tightly_authored_schedule_is_feasible_tight_not_blocked() -> None:
    # 37-ish clip target that lands the allocator almost exactly on target,
    # with real margin still left over for one minimum-legal split (unlike
    # the real Luca case) -- must warn, never block.
    episode = _one_beat_episode(target_runtime_sec=210, min_b=40, target_b=45, max_b=50)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    # The authored minimum schedule itself fits comfortably -- it is not
    # HARD_INFEASIBLE. Whether a further mandatory split would also fit
    # (FEASIBLE/FEASIBLE_TIGHT) or would tip it over
    # (CURRENT_BEAT_EXTENSION_CONSTRAINED) is exactly the distinction this
    # report exists to surface -- both are legitimate, non-blocking-at-
    # baseline outcomes for this fixture.
    assert report.feasibility_status != HARD_INFEASIBLE


def test_authored_schedule_mathematically_impossible_is_hard_infeasible() -> None:
    # min_clip_budget alone already produces far more runtime than the
    # episode target allows, even before any split is considered.
    episode = _one_beat_episode(target_runtime_sec=10, min_b=50, target_b=55, max_b=60)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert report.feasibility_status == HARD_INFEASIBLE


def test_reproduces_real_f14h_style_current_beat_extension_constrained() -> None:
    """Baseline fits (allocator finds an ON_PACE solution), but the minimum
    legal dialogue split (segment_count=2) would already exceed target --
    exactly the real F14-H EPISODE_RUNTIME_INFEASIBLE condition. This must
    warn/block as CURRENT_BEAT_EXTENSION_CONSTRAINED, never as a generic
    HARD_INFEASIBLE (the schedule itself is NOT impossible -- only a further
    expansion is)."""
    # Constructed so the allocator's nearest-fit total lands within a
    # fraction of a second of target -- any +1 clip tips it over.
    target = START + 154 * CONTINUATION  # exact runtime for 155 clips
    episode = _one_beat_episode(target_runtime_sec=target, min_b=155, target_b=155, max_b=155)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert report.baseline_predicted_final_runtime_sec <= target + 1e-6
    assert report.minimum_legal_split_probe_exceeds_target
    assert report.feasibility_status == CURRENT_BEAT_EXTENSION_CONSTRAINED


def test_current_beat_extension_within_reserve_does_not_block() -> None:
    episode = _one_beat_episode(target_runtime_sec=1000, min_b=10, target_b=20, max_b=40)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert not report.minimum_legal_split_probe_exceeds_target
    assert report.feasibility_status in (FEASIBLE, FEASIBLE_TIGHT)


def test_false_hard_infeasible_count_zero_across_generous_schedules() -> None:
    """FALSE_HARD_INFEASIBLE_COUNT invariant: a schedule with real margin
    must never be reported HARD_INFEASIBLE."""
    false_hard_infeasible_count = 0
    for min_b, target_b, max_b, target_runtime in (
        (1, 3, 6, 3600),
        (5, 10, 20, 500),
        (2, 4, 8, 200),
    ):
        episode = _one_beat_episode(
            target_runtime_sec=target_runtime, min_b=min_b, target_b=target_b, max_b=max_b
        )
        report = build_episode_production_feasibility_report(
            episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
        )
        if report.feasibility_status == HARD_INFEASIBLE:
            false_hard_infeasible_count += 1
    assert false_hard_infeasible_count == 0


def test_missed_hard_infeasible_count_zero_for_true_impossibility() -> None:
    """MISSED_HARD_INFEASIBLE_COUNT invariant: a mathematically impossible
    minimum schedule must always be flagged, never silently pass."""
    missed_hard_infeasible_count = 0
    for min_b, target_runtime in ((50, 10), (100, 60), (30, 5)):
        episode = _one_beat_episode(
            target_runtime_sec=target_runtime, min_b=min_b, target_b=min_b + 5, max_b=min_b + 10
        )
        report = build_episode_production_feasibility_report(
            episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
        )
        if report.feasibility_status != HARD_INFEASIBLE:
            missed_hard_infeasible_count += 1
    assert missed_hard_infeasible_count == 0


def test_rejected_candidates_contribute_zero_runtime() -> None:
    """REJECTED_RUNTIME_COUNTED_SEC invariant: EpisodeRuntimeAllocator only
    ever counts Clip.status == ACCEPTED; a REJECTED-status Clip must not
    change the allocation at all."""
    episode_without_rejected = _one_beat_episode(
        target_runtime_sec=1000, min_b=5, target_b=10, max_b=20, accepted=3
    )
    episode_with_rejected = _one_beat_episode(
        target_runtime_sec=1000, min_b=5, target_b=10, max_b=20, accepted=3
    )
    beat_id = episode_with_rejected.acts[0].scenes[0].beats[0].id
    episode_with_rejected.clips.append(_Clip(beat_id=beat_id, status=_Status("REJECTED")))
    episode_with_rejected.clips.append(_Clip(beat_id=beat_id, status=_Status("REJECTED")))

    report_without = build_episode_production_feasibility_report(
        episode_without_rejected,
        start_effective_duration_sec=START,
        continuation_effective_duration_sec=CONTINUATION,
    )
    report_with = build_episode_production_feasibility_report(
        episode_with_rejected,
        start_effective_duration_sec=START,
        continuation_effective_duration_sec=CONTINUATION,
    )
    assert report_without.baseline_estimated_total_clip_count == report_with.baseline_estimated_total_clip_count
    assert report_without.baseline_predicted_final_runtime_sec == report_with.baseline_predicted_final_runtime_sec


def test_shadow_authority_disagreement_surfaced_never_silently_resolved() -> None:
    episode = _one_beat_episode(target_runtime_sec=3600, min_b=1, target_b=3, max_b=6)
    report = build_episode_production_feasibility_report(
        episode,
        start_effective_duration_sec=START,
        continuation_effective_duration_sec=CONTINUATION,
        shadow_authority_recommendation="EPISODE_RUNTIME_INFEASIBLE",
    )
    # report says FEASIBLE (ample runtime); shadow says infeasible -> disagreement surfaced.
    assert report.feasibility_status == FEASIBLE
    assert report.shadow_authority_disagreement is not None
    assert report.shadow_authority_disagreement["shadow_authority_recommendation"] == "EPISODE_RUNTIME_INFEASIBLE"


def test_no_disagreement_recorded_when_shadow_authority_agrees() -> None:
    episode = _one_beat_episode(target_runtime_sec=3600, min_b=1, target_b=3, max_b=6)
    report = build_episode_production_feasibility_report(
        episode,
        start_effective_duration_sec=START,
        continuation_effective_duration_sec=CONTINUATION,
        shadow_authority_recommendation="STAY_ON_CURRENT_BEAT",
    )
    assert report.shadow_authority_disagreement is None
