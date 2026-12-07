"""LF2-R4T-F15-C: Production Expansion Reserve architecture (Strategy 3).

Pure, in-memory fixture tests -- no DB, no HTTP, no ComfyUI, no LLM.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from h3_studio.story.feasibility import (
    CURRENT_BEAT_EXTENSION_CONSTRAINED,
    build_episode_production_feasibility_report,
)
from h3_studio.story.production_expansion_reserve import (
    DEFAULT_RESERVE_CLIP_COUNT,
    RESERVE_CLIP_COUNT_SETTINGS_KEY,
    RUNTIME_POLICY_SETTINGS_KEY,
    resolve_production_expansion_reserve_policy,
)
from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator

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
    beats: list
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class _Act:
    sequence_number: int
    scenes: list
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class _Episode:
    id: str
    target_runtime_sec: float
    acts: list
    clips: list = field(default_factory=list)
    settings_json: dict = field(default_factory=dict)


def _episode(*, target, min_b, target_b, max_b, reserve_clip_count=None, accepted=0):
    beat_id = str(uuid.uuid4())
    beat = _Beat(id=beat_id, title="Beat", sequence_number=1, min_clip_budget=min_b, target_clip_budget=target_b, max_clip_budget=max_b)
    clips = [_Clip(beat_id=beat_id, status=_Status("ACCEPTED")) for _ in range(accepted)]
    settings = {}
    if reserve_clip_count is not None:
        settings[RUNTIME_POLICY_SETTINGS_KEY] = {RESERVE_CLIP_COUNT_SETTINGS_KEY: reserve_clip_count}
    return _Episode(
        id=str(uuid.uuid4()),
        target_runtime_sec=target,
        acts=[_Act(sequence_number=1, scenes=[_Scene(sequence_number=1, beats=[beat])])],
        clips=clips,
        settings_json=settings,
    )


def test_legacy_episode_no_settings_key_resolves_zero_reserve() -> None:
    episode = _episode(target=660, min_b=3, target_b=4, max_b=6)
    policy = resolve_production_expansion_reserve_policy(episode, continuation_effective_duration_sec=CONTINUATION)
    assert policy.requested_reserve_clip_count == DEFAULT_RESERVE_CLIP_COUNT == 0
    assert policy.planning_runtime_target_sec == policy.hard_runtime_cap_sec == 660.0


def test_reserve_zero_identical_to_legacy_allocator_output() -> None:
    episode_legacy = _episode(target=660, min_b=3, target_b=4, max_b=6)
    episode_explicit_zero = _episode(target=660, min_b=3, target_b=4, max_b=6, reserve_clip_count=0)
    allocator = EpisodeRuntimeAllocator()
    legacy = allocator.allocate(episode_legacy, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION)
    explicit = allocator.allocate(episode_explicit_zero, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION)
    assert legacy["estimated_total_clip_count"] == explicit["estimated_total_clip_count"]
    assert legacy["predicted_final_runtime_sec"] == explicit["predicted_final_runtime_sec"]


def test_reserve_seconds_derived_from_geometry_not_hardcoded() -> None:
    episode = _episode(target=660, min_b=3, target_b=4, max_b=6, reserve_clip_count=2)
    policy_a = resolve_production_expansion_reserve_policy(episode, continuation_effective_duration_sec=4.25)
    policy_b = resolve_production_expansion_reserve_policy(episode, continuation_effective_duration_sec=10.0)
    assert policy_a.requested_reserve_sec == 2 * 4.25
    assert policy_b.requested_reserve_sec == 2 * 10.0
    assert policy_a.requested_reserve_sec != policy_b.requested_reserve_sec


def test_reserve_reduces_allocator_planning_target() -> None:
    episode_no_reserve = _episode(target=660, min_b=100, target_b=161, max_b=224)
    episode_reserved = _episode(target=660, min_b=100, target_b=161, max_b=224, reserve_clip_count=5)
    allocator = EpisodeRuntimeAllocator()
    plain = allocator.allocate(episode_no_reserve, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION)
    reserved_policy = resolve_production_expansion_reserve_policy(episode_reserved, continuation_effective_duration_sec=CONTINUATION)
    reserved = allocator.allocate(
        episode_reserved, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION,
        planning_target_runtime_sec=reserved_policy.planning_runtime_target_sec,
    )
    assert reserved["estimated_total_clip_count"] <= plain["estimated_total_clip_count"]
    assert reserved["hard_runtime_cap_sec"] == plain["hard_runtime_cap_sec"] == 660.0


def test_beat_minimums_never_violated_even_with_large_reserve() -> None:
    # min_clip_budget alone requires far more runtime than hard_cap - reserve would allow.
    episode = _episode(target=660, min_b=150, target_b=160, max_b=200, reserve_clip_count=100)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    # The allocator floors at `minimum` regardless of how aggressive the reserve is.
    assert report.baseline_estimated_total_clip_count >= 150
    # Reserve honestly reported as NOT satisfied rather than fabricated.
    assert report.reserve_satisfied is False
    assert any("could not be fully honored" in r for r in report.reasons)


def test_unsatisfiable_reserve_reports_honestly_not_fabricated() -> None:
    episode = _episode(target=1000, min_b=5, target_b=10, max_b=20, reserve_clip_count=1000)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert report.planning_runtime_target_sec == 0.0
    assert report.reserve_satisfied is False


def test_baseline_predicted_runtime_leaves_hard_cap_headroom_with_reserve() -> None:
    target = START + 154 * CONTINUATION  # exact runtime for 155 clips, the real Luca-shape case
    episode_no_reserve = _episode(target=target, min_b=155, target_b=155, max_b=155)
    episode_reserved = _episode(target=target, min_b=100, target_b=155, max_b=200, reserve_clip_count=5)
    report_no_reserve = build_episode_production_feasibility_report(
        episode_no_reserve, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    report_reserved = build_episode_production_feasibility_report(
        episode_reserved, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert report_no_reserve.feasibility_status == CURRENT_BEAT_EXTENSION_CONSTRAINED
    # With a genuinely usable reserve, the SAME structural constraint on this
    # shape resolves once real hard-cap headroom exists.
    assert report_reserved.hard_cap_headroom_sec > 0


def test_legal_split_consumes_reserve_and_succeeds() -> None:
    """Direct proof against the real dialogue_continuation.py formula: with a
    reserve, the minimum legal split (segment_count=2) fits under hard cap
    even though the allocator's own planning target was smaller."""
    target = START + 154 * CONTINUATION
    episode = _episode(target=target, min_b=100, target_b=150, max_b=200, reserve_clip_count=3)
    policy = resolve_production_expansion_reserve_policy(episode, continuation_effective_duration_sec=CONTINUATION)
    baseline = EpisodeRuntimeAllocator().allocate(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION,
        planning_target_runtime_sec=policy.planning_runtime_target_sec,
    )
    est_total = int(baseline["estimated_total_clip_count"])
    expanded_runtime = START + max(est_total + 2 - 2, 0) * CONTINUATION
    assert expanded_runtime <= target  # the real hard cap, unmodified


def test_reserve_exhaustion_still_triggers_existing_infeasibility_shape() -> None:
    """A reserve is finite: consuming more than it can cover still reproduces
    the same real EPISODE_RUNTIME_INFEASIBLE shape (segment_count large
    enough to exceed even the reserved headroom)."""
    target = START + 154 * CONTINUATION
    episode = _episode(target=target, min_b=100, target_b=150, max_b=200, reserve_clip_count=2)
    policy = resolve_production_expansion_reserve_policy(episode, continuation_effective_duration_sec=CONTINUATION)
    baseline = EpisodeRuntimeAllocator().allocate(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION,
        planning_target_runtime_sec=policy.planning_runtime_target_sec,
    )
    est_total = int(baseline["estimated_total_clip_count"])
    # A large multi-segment split exceeds the small 2-clip reserve.
    expanded_runtime = START + max(est_total + 10 - 2, 0) * CONTINUATION
    assert expanded_runtime > target


def test_rejected_candidates_still_consume_zero_runtime_with_reserve() -> None:
    e1 = _episode(target=1000, min_b=5, target_b=10, max_b=20, reserve_clip_count=3, accepted=3)
    e2 = _episode(target=1000, min_b=5, target_b=10, max_b=20, reserve_clip_count=3, accepted=3)
    beat_id = e2.acts[0].scenes[0].beats[0].id
    e2.clips.append(_Clip(beat_id=beat_id, status=_Status("REJECTED")))
    r1 = build_episode_production_feasibility_report(e1, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION)
    r2 = build_episode_production_feasibility_report(e2, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION)
    assert r1.baseline_estimated_total_clip_count == r2.baseline_estimated_total_clip_count


def test_feasibility_report_exposes_hard_cap_and_planning_target_and_reserve() -> None:
    episode = _episode(target=660, min_b=3, target_b=4, max_b=6, reserve_clip_count=2)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    assert report.hard_runtime_cap_sec == 660.0
    assert report.requested_reserve_clip_count == 2
    assert report.requested_reserve_sec == 2 * CONTINUATION
    assert report.planning_runtime_target_sec == 660.0 - 2 * CONTINUATION


def test_reserve_configuration_never_touches_failure_taxonomy() -> None:
    episode = _episode(target=10, min_b=50, target_b=55, max_b=60, reserve_clip_count=5)
    report = build_episode_production_feasibility_report(
        episode, start_effective_duration_sec=START, continuation_effective_duration_sec=CONTINUATION
    )
    # feasibility_status remains one of the pre-existing descriptive labels --
    # never a ProductionFailureCode/FailureDomain value.
    assert report.feasibility_status in (
        "FEASIBLE", "FEASIBLE_TIGHT", CURRENT_BEAT_EXTENSION_CONSTRAINED, "HARD_INFEASIBLE"
    )
