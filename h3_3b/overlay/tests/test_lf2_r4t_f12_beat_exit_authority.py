"""Regression test for LF2-R4T-F12 live-run finding: completing every
required_event must NOT alone end a Beat.

Found live on the real Luca episode: after Clip 3 approved all three of a
Beat's required_events (with the reviewer explicitly passing
``exit_condition_met=False``, meaning "not yet"), the Beat silently advanced
to the next Beat anyway. Root cause: both ``story/progress.py`` (the
approval-time promotion decision) and ``story/pacing_authority.py`` (the
next-Clip planning gate) computed
``exit_met = min_reached and (exit_condition_met or all_required_met)`` --
the ``or all_required_met`` branch let a fully-ticked event checklist
substitute for a genuine, explicit exit_condition confirmation, even though
``record_approved_clip_progress``'s own docstring says only the explicit
review receipt may promote a Beat. The number of Clips a Beat actually uses
within [min, target, max] is meant to be a creative pacing decision, not an
automatic checklist trigger.
"""

from __future__ import annotations

from h3_studio.db.models import Act, Beat, Clip, Episode, Project, Scene
from h3_studio.domain.enums import ClipStatus
from h3_studio.story.pacing_authority import build_beat_execution_plan
from h3_studio.story.progress import record_approved_clip_progress


def _beat_with_all_events_satisfied(session):
    project = Project(name="ExitAuthority", slug="exit-authority")
    episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=60)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene,
        sequence_number=1,
        title="Beat",
        required_events_json=["first", "second"],
        min_clip_budget=1,
        target_clip_budget=2,
        max_clip_budget=3,
        exit_condition="The moment is genuinely resolved.",
    )
    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
    )
    session.add_all([project, act, scene, beat, clip])
    session.commit()
    return episode, beat, clip


def test_all_required_events_satisfied_does_not_alone_end_the_beat(session) -> None:
    episode, beat, clip = _beat_with_all_events_satisfied(session)

    record_approved_clip_progress(
        episode,
        clip,
        confirmed_events=("first", "second"),
        exit_condition_met=False,
    )

    assert set(beat.progress_json["required_events_remaining"]) == set()
    assert beat.progress_json["exit_condition_met"] is False
    assert beat.progress_json["status"] == "ACTIVE"


def test_explicit_exit_condition_met_still_ends_the_beat(session) -> None:
    episode, beat, clip = _beat_with_all_events_satisfied(session)

    record_approved_clip_progress(
        episode,
        clip,
        confirmed_events=("first", "second"),
        exit_condition_met=True,
    )

    assert beat.progress_json["exit_condition_met"] is True
    assert beat.progress_json["status"] == "COMPLETED"


def test_pacing_plan_is_not_exit_eligible_from_events_alone() -> None:
    beat = type(
        "FakeBeat",
        (),
        {
            "id": "beat-1",
            "events": (),
            "required_events_json": ["first", "second"],
            "min_clip_budget": 1,
            "target_clip_budget": 2,
            "max_clip_budget": 3,
        },
    )()

    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=1,
        actual_events=("first", "second"),
        actual_exit_condition_met=False,
    )

    assert plan.status != "EXIT_ELIGIBLE"

    plan_with_confirmation = build_beat_execution_plan(
        beat,
        accepted_clip_count=1,
        actual_events=("first", "second"),
        actual_exit_condition_met=True,
    )
    assert plan_with_confirmation.status == "EXIT_ELIGIBLE"


def test_out_of_order_event_satisfaction_does_not_deadlock_a_later_slot() -> None:
    """LF2-R4T-F12 live-run finding: the live Luca episode's real Alberto-entrance
    Beat approved event-3 (physical greeting) before event-2 (recognition) --
    a legitimate reviewer call, since event-3 is what the actual rendered
    Clip showed. The static per-ordinal schedule assigns exactly one
    required event per slot in declared order (unit-3 -> event-3), so once
    event-3 was satisfied early at ordinal 2, unit-3's own slot had nothing
    left to allow -- ``allowed_event_ids_this_clip`` came back empty and
    every subsequent planning attempt failed with
    STORY_ALIGNMENT_NO_PROGRESS / LLM_EVENT_OUTSIDE_CURRENT_SCHEDULE,
    permanently blocking the remaining events (event-2, event-4) from ever
    being scheduled again."""

    beat = type(
        "FakeBeat",
        (),
        {
            "id": "beat-2",
            "events": (),
            "required_events_json": ["event one", "event two", "event three", "event four"],
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
        },
    )()

    # Two Clips accepted: the first satisfied event-1, the second satisfied
    # event-3 out of order (event-2 was skipped over).
    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=2,
        actual_events=("event one", "event three"),
        actual_exit_condition_met=False,
    )

    assert plan.allowed_event_ids_this_clip, "the third slot must not deadlock with an empty allowance"
    assert set(plan.allowed_event_ids_this_clip) <= {"event-2", "event-4"}
    assert "event-3" not in plan.allowed_event_ids_this_clip


def test_beat_running_past_target_within_max_does_not_deadlock() -> None:
    """LF2-R4T-F13 real-production finding (Clip 8, live Luca episode): all
    required_events satisfied and accepted_clip_count reached
    target_clip_budget, but exit_condition_met is still False (a legitimate
    "run one more Clip within budget" pacing decision -- explicitly allowed
    by BEAT_OVER_TARGET_WARNING/"OVER_TARGET" status, not an error). The
    schedule used to size itself to target_clip_budget only, so there was no
    fresh unit left once accepted_clip_count reached target -- the ordinal
    clamp kept resolving to the same already-completed last unit forever,
    permanently deadlocking every further Clip with
    REPEATED_COMPLETED_DRAMATIC_UNIT even though the Beat's own budget
    status correctly allows continuing up to max_clip_budget."""

    beat = type(
        "FakeBeat",
        (),
        {
            "id": "beat-3",
            "events": (),
            "required_events_json": ["event one", "event two", "event three", "event four"],
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
        },
    )()

    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=4,
        actual_events=("event one", "event two", "event three", "event four"),
        actual_exit_condition_met=False,
    )

    assert plan.status != "REPLAN_REQUIRED"
    assert plan.current_scheduled_unit is not None
    current_unit_id = plan.current_scheduled_unit["unit_id"]
    assert current_unit_id not in plan.do_not_repeat_unit_ids, (
        "the 5th (within-max) unit must be a fresh slot, not already completed"
    )
