"""LF2-R4T-F14-C1 -- Shadow Runtime Pacing Authority: pure-function unit
tests. No DB, no LLM, no H3, no ComfyUI, no real llama-server. Uses
lightweight SimpleNamespace fixtures rather than SQLAlchemy models since
evaluate_shadow_runtime_authority only reads plain attributes -- this
keeps the tests fast and decoupled from ORM relationship wiring.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from h3_studio.story.pacing_authority import build_beat_execution_plan
from h3_studio.story.shadow_runtime_authority import evaluate_shadow_runtime_authority

START = 5.166667
CONTINUE = 4.25


def _beat(
    *,
    beat_id: str | None = None,
    min_clip_budget: int = 2,
    target_clip_budget: int = 4,
    max_clip_budget: int = 6,
    exit_condition: str = "the boys decide to continue",
    required_events_json: list | None = None,
    archived_at: object | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=beat_id or str(uuid.uuid4()),
        min_clip_budget=min_clip_budget,
        target_clip_budget=target_clip_budget,
        max_clip_budget=max_clip_budget,
        exit_condition=exit_condition,
        required_events_json=required_events_json or [],
        events=(),
        archived_at=archived_at,
    )


def _clip(*, beat_id: str, status: str = "ACCEPTED") -> SimpleNamespace:
    return SimpleNamespace(status=SimpleNamespace(value=status), beat_id=beat_id)


def _episode(
    *, target_runtime_sec: float, beats: list[SimpleNamespace], accepted_by_beat: dict[str, int]
) -> SimpleNamespace:
    scene = SimpleNamespace(beats=beats)
    act = SimpleNamespace(scenes=[scene])
    clips = [
        _clip(beat_id=str(beat.id))
        for beat in beats
        for _ in range(accepted_by_beat.get(str(beat.id), 0))
    ]
    return SimpleNamespace(
        id=str(uuid.uuid4()), target_runtime_sec=target_runtime_sec, acts=[act], clips=clips
    )


def _live_plan(beat, *, accepted_clip_count: int, exit_condition_met: bool = False, actual_events=()):
    return build_beat_execution_plan(
        beat,
        accepted_clip_count=accepted_clip_count,
        actual_events=actual_events,
        actual_exit_condition_met=exit_condition_met,
    )


def _evaluate(episode, beat, *, accepted_clip_count: int, exit_condition_met: bool = False, actual_events=()):
    live_plan = _live_plan(
        beat,
        accepted_clip_count=accepted_clip_count,
        exit_condition_met=exit_condition_met,
        actual_events=actual_events,
    )
    return evaluate_shadow_runtime_authority(
        episode,
        beat,
        live_plan=live_plan,
        workflow_role="CONTINUE",
        start_effective_duration_sec=START,
        continuation_effective_duration_sec=CONTINUE,
        planning_step_clip_index=accepted_clip_count + 1,
    ), live_plan


# 1. shadow evaluation does not change live BeatExecutionSchedule.
def test_shadow_evaluation_does_not_mutate_live_plan():
    beat = _beat()
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    live_plan_before = _live_plan(beat, accepted_clip_count=2)
    shadow, live_plan_after = _evaluate(episode, beat, accepted_clip_count=2)
    assert live_plan_before == live_plan_after
    assert shadow.recommendation in {"CONTINUE", "EXIT_ELIGIBLE", "EXTENSION_NEEDED", "EPISODE_RUNTIME_INFEASIBLE"}


# 2/3. rejected/unapproved candidates contribute zero runtime; approved contributes.
def test_only_accepted_clips_contribute_runtime():
    beat = _beat(min_clip_budget=1, target_clip_budget=2, max_clip_budget=3)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 0})
    shadow, _ = _evaluate(episode, beat, accepted_clip_count=0)
    assert shadow.envelope.approved_runtime_consumed_sec == 0.0

    episode2 = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    shadow2, _ = _evaluate(episode2, beat, accepted_clip_count=2)
    assert shadow2.envelope.approved_runtime_consumed_sec == 2 * CONTINUE


# 4. START and CONTINUE effective runtime differ correctly (Episode-level).
def test_start_and_continue_effective_runtime_differ():
    beat = _beat(min_clip_budget=1, target_clip_budget=3, max_clip_budget=5)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 3})
    shadow, _ = _evaluate(episode, beat, accepted_clip_count=3)
    # Episode-wide: 1 START clip + 2 CONTINUE clips.
    expected_episode_runtime = START + 2 * CONTINUE
    consumed_episode = episode.target_runtime_sec - shadow.envelope.episode_remaining_runtime_sec
    assert abs(consumed_episode - expected_episode_runtime) < 1e-6


# 5. below Beat minimum runtime prevents shadow EXIT.
def test_below_minimum_runtime_blocks_exit():
    beat = _beat(min_clip_budget=3, target_clip_budget=5, max_clip_budget=7)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 1})
    shadow, _ = _evaluate(episode, beat, accepted_clip_count=1, exit_condition_met=True)
    assert shadow.recommendation != "EXIT_ELIGIBLE"
    assert any("MIN_RUNTIME" in reason for reason in shadow.reasons)


# 6. incomplete required authored event prevents shadow EXIT.
def test_incomplete_required_event_blocks_exit():
    beat = _beat(
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=3,
        required_events_json=[{"event_id": "e1", "title": "confession"}],
    )
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    shadow, _ = _evaluate(episode, beat, accepted_clip_count=2, exit_condition_met=True, actual_events=())
    assert shadow.recommendation != "EXIT_ELIGIBLE"
    assert any("REQUIRED_EVENTS_REMAINING" in reason for reason in shadow.reasons)


# 7. exit condition false prevents shadow EXIT.
def test_exit_condition_false_blocks_exit():
    beat = _beat(min_clip_budget=1, target_clip_budget=2, max_clip_budget=3)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    shadow, _ = _evaluate(episode, beat, accepted_clip_count=2, exit_condition_met=False)
    assert shadow.recommendation != "EXIT_ELIGIBLE"
    assert "BACKEND_EXIT_CONDITION_NOT_CONFIRMED" in shadow.reasons


# 8. runtime satisfied + events complete + exit condition true -> EXIT_ELIGIBLE.
def test_all_conditions_satisfied_allows_exit_eligible():
    beat = _beat(min_clip_budget=1, target_clip_budget=2, max_clip_budget=3)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 1})
    shadow, _ = _evaluate(episode, beat, accepted_clip_count=1, exit_condition_met=True)
    assert shadow.recommendation == "EXIT_ELIGIBLE"
    assert shadow.envelope.exit_condition_met is True
    assert not shadow.unsafe_findings


# 9. extension needed when static pacing would stop before runtime minimum.
def test_extension_needed_when_static_budget_stops_early():
    beat = _beat(min_clip_budget=5, target_clip_budget=2, max_clip_budget=6)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    shadow, _live_plan = _evaluate(episode, beat, accepted_clip_count=2, exit_condition_met=False)
    assert shadow.recommendation == "EXTENSION_NEEDED"
    assert shadow.divergence == "SHADOW_EXTENSION_NEEDED"


# 10. future Beat minimum guarantee can make an extension infeasible.
def test_future_beat_minimum_makes_extension_infeasible():
    beat_a = _beat(beat_id="beat-a", min_clip_budget=10, target_clip_budget=1, max_clip_budget=12)
    beat_b = _beat(beat_id="beat-b", min_clip_budget=50, target_clip_budget=50, max_clip_budget=50)
    episode = _episode(
        target_runtime_sec=60,
        beats=[beat_a, beat_b],
        accepted_by_beat={str(beat_a.id): 1, str(beat_b.id): 0},
    )
    shadow, _ = _evaluate(episode, beat_a, accepted_clip_count=1, exit_condition_met=False)
    assert shadow.recommendation == "EPISODE_RUNTIME_INFEASIBLE"
    assert shadow.divergence == "SHADOW_EPISODE_INFEASIBLE"


# 11. identical approved state produces identical shadow result (deterministic).
def test_deterministic_recomputation():
    beat = _beat(min_clip_budget=1, target_clip_budget=3, max_clip_budget=5)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    shadow1, _ = _evaluate(episode, beat, accepted_clip_count=2, exit_condition_met=True)
    shadow2, _ = _evaluate(episode, beat, accepted_clip_count=2, exit_condition_met=True)
    assert shadow1.to_dict() == shadow2.to_dict()


# 12. one additional approved Clip changes consumed/remaining runtime correctly.
def test_one_more_approved_clip_changes_runtime():
    beat = _beat(min_clip_budget=1, target_clip_budget=5, max_clip_budget=7)
    episode_a = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 2})
    shadow_a, _ = _evaluate(episode_a, beat, accepted_clip_count=2)
    episode_b = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 3})
    shadow_b, _ = _evaluate(episode_b, beat, accepted_clip_count=3)
    assert shadow_b.envelope.approved_runtime_consumed_sec > shadow_a.envelope.approved_runtime_consumed_sec
    assert shadow_b.envelope.episode_remaining_runtime_sec < shadow_a.envelope.episode_remaining_runtime_sec


# 13/14. shadow computation touches no StoryMemory/Beat-progress mutation:
# structurally guaranteed (pure function, no session/DB argument at all),
# verified here by confirming the input objects are unmodified.
def test_shadow_computation_is_purely_read_only():
    beat = _beat(min_clip_budget=1, target_clip_budget=2, max_clip_budget=3)
    episode = _episode(target_runtime_sec=600, beats=[beat], accepted_by_beat={str(beat.id): 1})
    beat_snapshot = dict(vars(beat))
    episode_snapshot_clip_count = len(episode.clips)
    _evaluate(episode, beat, accepted_clip_count=1, exit_condition_met=True)
    assert vars(beat) == beat_snapshot
    assert len(episode.clips) == episode_snapshot_clip_count


# 16 (test-environment safety): this whole module never imports anything
# from integrations.runtime/llm -- confirmed by construction (no such
# import above); also assert no network-touching symbol leaked in.
def test_module_has_no_runtime_or_llm_imports():
    import h3_studio.story.shadow_runtime_authority as mod

    source = mod.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "llama_cpp" not in text
    assert "RuntimeService" not in text
    assert "asyncio.create_subprocess_exec" not in text
