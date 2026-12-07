"""LF2-R4T-F14-D1R -- _build_scheduled_units runtime-first compatibility.

The D1 acceptance report documented a real gap: a Beat's static
max_clip_budget sized the schedule's unit count, so a legitimate live
continuation (F14-D1) pushing accepted_clip_count to/past max_clip_budget
under C2 runtime-first authority had its next ordinal clamp onto the final,
already-completed authored unit, permanently deadlocking with
REPEATED_COMPLETED_DRAMATIC_UNIT. These tests prove the fix
(extend_scheduled_units_for_progress) closes that gap without weakening
repeated-dramatic-unit protection or reintroducing a hidden static cap, in
both the fresh-plan path (build_beat_execution_plan) and the persisted-
schedule path (StoryExecutionAuthority.beat_plan), and that a genuinely
infeasible continuation still fails through the deterministic Episode-
runtime replan path rather than manufacturing unlimited schedule capacity.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from h3_studio.db.models import Act, Beat, Episode, Project, Scene
from h3_studio.planning.quality_gate import detect_scheduled_unit_repetition
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.dialogue_continuation import (
    DialogueContinuationError,
    materialize_dialogue_continuation,
)
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import DialogueSegment, DialogueSplitPlan
from h3_studio.story.authority_service import StoryExecutionAuthority
from h3_studio.story.pacing_authority import build_beat_execution_plan


def _spec() -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="continuation segment",
        style="cinematic",
        continuity="continuous",
        camera="medium",
        actions="Character continues speaking.",
        audio="ambience",
        ending_state="mid-sentence",
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="A",
                subject_id="subject-a", entity_id="entity-a",
                audio_slot_index=1, picture_slot_indexes=(1,),
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="we had lost everything."),),
        first_speaker="s1",
        last_speaker="s1",
    )


def test_schedule_extends_past_static_max_without_repeating_completed_unit() -> None:
    beat = Beat(
        sequence_number=1, title="Confession",
        min_clip_budget=1, target_clip_budget=2, max_clip_budget=2,
        required_events_json=[],
    )
    # accepted_clip_count already AT the static max: the legacy sizing
    # (target_slots = max(max_clip_budget, min_clip_budget, 1) == 2) would
    # clamp ordinal 3 back onto unit 2, which is already completed.
    plan = build_beat_execution_plan(beat, accepted_clip_count=2, actual_events=())
    assert len(plan.scheduled_units) == 3
    current = plan.current_scheduled_unit
    assert current is not None
    assert current["unit_id"] not in plan.do_not_repeat_unit_ids
    assert current["unit_id"] == f"{beat.id}:unit:continuation:3"
    assert current["exit_allowed"] is False

    # The quality gate that actually enforces REPEATED_COMPLETED_DRAMATIC_UNIT
    # must not fire against the extended (fresh) unit.
    packet = {
        "beat_execution_plan": {
            "current_scheduled_unit": current,
            "do_not_repeat_unit_ids": list(plan.do_not_repeat_unit_ids),
            "recently_completed_unit_ids": list(plan.recently_completed_unit_ids),
        }
    }

    class _FakePacket:
        beat_execution_plan = packet["beat_execution_plan"]
        beat_progress = None

    assert detect_scheduled_unit_repetition(_spec(), _FakePacket()) == []


def test_schedule_extension_is_exactly_progress_sized_not_unbounded() -> None:
    beat = Beat(
        sequence_number=1, title="Confession",
        min_clip_budget=1, target_clip_budget=2, max_clip_budget=2,
        required_events_json=[],
    )
    # Only one Clip past the old static max -- extension must add exactly
    # one unit, never a large/arbitrary fixed slot count.
    plan = build_beat_execution_plan(beat, accepted_clip_count=2, actual_events=())
    assert len(plan.scheduled_units) == 3
    plan_two_past = build_beat_execution_plan(beat, accepted_clip_count=3, actual_events=())
    assert len(plan_two_past.scheduled_units) == 4


def test_within_static_max_schedule_is_unchanged() -> None:
    """No regression for the ordinary case: extension only ever engages once
    accepted_clip_count reaches/exceeds the old static ceiling."""
    beat = Beat(
        sequence_number=1, title="Confession",
        min_clip_budget=1, target_clip_budget=2, max_clip_budget=3,
        required_events_json=[],
    )
    plan = build_beat_execution_plan(beat, accepted_clip_count=1, actual_events=())
    assert len(plan.scheduled_units) == 3
    assert all(
        not str(unit["unit_id"]).endswith(":continuation:" + str(unit.get("beat_clip_ordinal")))
        for unit in plan.scheduled_units
    )


def _seed_beat_and_episode(session, *, min_clip: int, target_clip: int, max_clip: int, target_runtime_sec: float):
    project = Project(name="D1R", slug=f"d1r-{uuid.uuid4().hex[:8]}")
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=target_runtime_sec)
    act = Act(episode=episode, sequence_number=1, title="Act")
    scene = Scene(act=act, sequence_number=1, title="Scene")
    beat = Beat(
        scene=scene, sequence_number=1, title="Confession",
        min_clip_budget=min_clip, target_clip_budget=target_clip, max_clip_budget=max_clip,
        required_events_json=[],
    )
    session.add_all([project, episode, act, scene, beat])
    session.flush()
    return episode, beat


def test_persisted_schedule_record_extends_via_authority_service(session) -> None:
    """The persisted BeatExecutionScheduleRecord is frozen at first creation
    for unit-id stability -- but StoryExecutionAuthority.beat_plan() must
    still extend it on read, not silently clamp onto its frozen final unit,
    once accepted_clip_count legitimately exceeds the frozen unit count."""
    episode, beat = _seed_beat_and_episode(
        session, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=6000.0
    )
    # First read (accepted_clip_count=0) persists a 2-unit schedule.
    plan0 = StoryExecutionAuthority.beat_plan(beat, [], session=session, episode=episode, runtime_first_enabled=True)
    StoryExecutionAuthority.ensure_schedule_record(session, episode, beat, plan0)
    session.commit()
    assert len(plan0.scheduled_units) == 2

    # A later read at accepted_clip_count=2 (already at the frozen record's
    # unit count) must extend past the persisted record, not clamp.
    plan_at_max = StoryExecutionAuthority.beat_plan(
        beat, _fake_accepted_clips(beat, count=2), session=session, episode=episode,
        runtime_first_enabled=True,
    )
    assert len(plan_at_max.scheduled_units) == 3
    current = plan_at_max.current_scheduled_unit
    assert current is not None
    assert current["unit_id"] not in plan_at_max.do_not_repeat_unit_ids
    assert current["unit_id"] == f"{beat.id}:unit:continuation:3"


def test_persisted_schedule_current_unit_carries_reflowed_remaining_events(session) -> None:
    episode, beat = _seed_beat_and_episode(
        session, min_clip=1, target_clip=4, max_clip=5, target_runtime_sec=6000.0
    )
    plan0 = StoryExecutionAuthority.beat_plan(
        beat, [], session=session, episode=episode, runtime_first_enabled=True
    )
    StoryExecutionAuthority.ensure_schedule_record(session, episode, beat, plan0)
    session.commit()

    accepted = [
        SimpleNamespace(
            status=SimpleNamespace(value="ACCEPTED"),
            beat_id=beat.id,
            actual_ending_state_json={"completed_events": ["event-3"]},
        )
    ]
    beat.required_events_json = [
        {"event_id": "event-1", "title": "event one"},
        {"event_id": "event-2", "title": "event two"},
        {"event_id": "event-3", "title": "event three"},
    ]
    plan = StoryExecutionAuthority.beat_plan(
        beat, accepted, session=session, episode=episode, runtime_first_enabled=True
    )
    assert plan.allowed_event_ids_this_clip
    assert plan.current_scheduled_unit is not None
    assert plan.current_scheduled_unit["allowed_event_ids"] == list(plan.allowed_event_ids_this_clip)


def _fake_accepted_clips(beat, *, count: int):
    from types import SimpleNamespace

    return [
        SimpleNamespace(status=SimpleNamespace(value="ACCEPTED"), beat_id=beat.id, actual_ending_state_json=None)
        for _ in range(count)
    ]


def test_infeasible_continuation_fails_via_replan_not_schedule_clamp(session) -> None:
    """The counterpart to the extension fix: when Episode runtime authority
    genuinely cannot support the continuation, materialize_dialogue_continuation
    must fail deterministically (DIALOGUE_REPLAN_REQUIRED) BEFORE any Clip or
    segment is created -- schedule extension must never be used to paper
    over a real infeasibility."""
    episode, beat = _seed_beat_and_episode(
        session, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=6.0,
    )
    continuation_id = f"cont-{uuid.uuid4().hex[:12]}"
    segments = (
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=1, segment_count=3,
            speaker_key="s1", text="one", is_final=False, estimated_speech_sec=1.0,
        ),
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=2, segment_count=3,
            speaker_key="s1", text="two", is_final=False, estimated_speech_sec=1.0,
        ),
        DialogueSegment(
            continuation_id=continuation_id, source_turn_order=1, segment_index=3, segment_count=3,
            speaker_key="s1", text="three", is_final=True, estimated_speech_sec=1.0,
        ),
    )
    split_plan = DialogueSplitPlan.from_segments(
        source_text="one two three", effective_new_footage_sec=4.25, segments=segments,
    )
    with pytest.raises(DialogueContinuationError, match="DIALOGUE_REPLAN_REQUIRED"):
        materialize_dialogue_continuation(
            session,
            project_id=episode.project_id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-a", split_plan=split_plan,
            accepted_clip_count=0, beat_max_clip_budget=beat.max_clip_budget,
        )
    # No plan/segment/Clip must have been created by the rejected attempt.
    from sqlalchemy import select

    from h3_studio.db.models import Clip, DialogueContinuationPlanRecord

    assert session.scalar(
        select(DialogueContinuationPlanRecord).where(
            DialogueContinuationPlanRecord.episode_id == episode.id
        )
    ) is None
    assert session.scalars(select(Clip).where(Clip.episode_id == episode.id)).first() is None
