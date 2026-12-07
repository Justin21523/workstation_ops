"""LF2-R4T-F14-C2 -- runtime-first Beat pacing promoted from shadow (C1) to
LIVE authority. Uses a real disposable SQLite DB (matching the established
B3/C1 fixture pattern) so relationship chains (beat.scene.act,
act.scenes[].beats[], etc.) are real, not hand-assembled. No LLM, no
render, no real llama-server -- environment="test" throughout.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Act, Clip, Episode, Project, Scene
from h3_studio.db.models import Beat as BeatModel
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.domain.enums import ClipStatus
from h3_studio.story.progress import resolve_story_position_for_next_clip, resolve_story_progress


@pytest.fixture()
def session_factory(tmp_path: Path):
    settings = AppSettings(
        environment="test", project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    return create_session_factory(engine)


def _seed(session_factory, *, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=600.0):
    with session_factory() as session:
        project = Project(name="C2 Test", slug=f"c2-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="C2 Test", target_runtime_sec=target_runtime_sec)
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(act_id=act.id, sequence_number=1, title="Scene A", goal="g", conflict="c")
        session.add(scene)
        session.flush()
        beat = BeatModel(
            scene_id=scene.id, sequence_number=1, title="Beat A",
            objective="o", exit_condition="explicit exit",
            min_clip_budget=min_clip, target_clip_budget=target_clip, max_clip_budget=max_clip,
        )
        session.add(beat)
        session.flush()
        session.commit()
        return episode.id, beat.id


def _approve_clip(session_factory, episode_id, beat_id, clip_index, *, exit_condition_met=False):
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        clip = Clip(
            episode_id=episode.id, act_id=beat.scene.act.id, scene_id=beat.scene.id, beat_id=beat.id,
            clip_index=clip_index, status=ClipStatus.ACCEPTED, purpose="develop",
            actual_ending_state_json={"exit_condition_met": exit_condition_met},
        )
        session.add(clip)
        session.commit()
        return clip.id


# 1/9. Historical deadlock class does not return: target budget reached
# with required event still pending / actual exit condition false, but
# runtime-first authority (Episode has plenty of headroom) allows
# legitimate continuation instead of BEAT_REPLAN_REQUIRED.
def test_max_budget_reached_without_exit_evidence_no_longer_deadlocks_when_runtime_first_enabled(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=6000.0)
    _approve_clip(session_factory, episode_id, beat_id, 1)
    _approve_clip(session_factory, episode_id, beat_id, 2)  # == max_clip_budget, no exit evidence

    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        # Legacy path (runtime_first disabled) reproduces the pre-C2 deadlock.
        with pytest.raises(ValueError, match="BEAT_REPLAN_REQUIRED"):
            resolve_story_position_for_next_clip(episode, session=session, runtime_first_enabled=False)

    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        # Runtime-first LIVE authority: Episode has 6000s of headroom, so
        # extension is legitimate -- no deadlock.
        position = resolve_story_position_for_next_clip(episode, session=session, runtime_first_enabled=True)
        assert position.beat_id == str(beat_id)
        assert position.beat_clip_number == 3


# 2. max/target budget reached and Beat is legitimately complete -- no filler.
def test_legitimate_completion_still_exits_under_runtime_first(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=6000.0)
    _approve_clip(session_factory, episode_id, beat_id, 1)
    _approve_clip(session_factory, episode_id, beat_id, 2, exit_condition_met=True)

    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        progress = resolve_story_progress(episode, runtime_first_enabled=True)
        # Beat is done; with only one Beat in the fixture the episode is complete.
        assert progress.status == "EPISODE_COMPLETE"


# 3. Episode-infeasible: extending this Beat would violate a future Beat's
# authored minimum -- runtime-first authority must NOT silently continue.
def test_extension_infeasible_when_future_beat_minimum_at_risk(session_factory):
    with session_factory() as session:
        project = Project(name="C2 Infeasible", slug=f"c2-infeasible-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="C2 Infeasible", target_runtime_sec=30.0)
        session.add(episode)
        session.flush()
        act = Act(episode_id=episode.id, sequence_number=1, title="Act A")
        session.add(act)
        session.flush()
        scene = Scene(act_id=act.id, sequence_number=1, title="Scene A", goal="g", conflict="c")
        session.add(scene)
        session.flush()
        # required_events_json gives Beat A a real, unmet obligation so
        # accepted_in_beat==target_clip_budget (static budget "would stop")
        # while a required event remains open (runtime authority "needs
        # more") -- see the module-level note: with min_clip_budget <=
        # target_clip_budget always true (DB CheckConstraint), a runtime
        # shortfall alone can never diverge from static_would_stop, since
        # both consumed and min-required seconds use the same per-clip
        # continuation constant. Only the required-event path can.
        beat_a = BeatModel(
            scene_id=scene.id, sequence_number=1, title="Beat A", objective="o", exit_condition="exit A",
            min_clip_budget=1, target_clip_budget=1, max_clip_budget=3,
            required_events_json=[{"event_id": "e1", "title": "a real confession"}],
        )
        beat_b = BeatModel(
            scene_id=scene.id, sequence_number=2, title="Beat B", objective="o", exit_condition="exit B",
            min_clip_budget=6, target_clip_budget=6, max_clip_budget=6,
        )
        session.add_all([beat_a, beat_b])
        session.flush()
        clip = Clip(
            episode_id=episode.id, act_id=act.id, scene_id=scene.id, beat_id=beat_a.id,
            clip_index=1, status=ClipStatus.ACCEPTED, purpose="develop",
            actual_ending_state_json={"exit_condition_met": False, "completed_events": []},
        )
        session.add(clip)
        session.commit()
        episode_id, beat_a_id = episode.id, beat_a.id

    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        for act in episode.acts:
            for s in act.scenes:
                for b in s.beats:
                    _ = b.title
        beat = session.get(BeatModel, beat_a_id)
        from h3_studio.story.authority_service import StoryExecutionAuthority

        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert plan.status == "REPLAN_REQUIRED"
        assert "RUNTIME_FIRST_EPISODE_INFEASIBLE" in plan.codes


# 4. Rejected/pending Candidates never consume runtime (approval-driven
# runtime invariant) -- only ACCEPTED Clips count.
def test_only_accepted_clips_consume_runtime(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=1, target_clip=3, max_clip=5, target_runtime_sec=600.0)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        # A REVIEW_PENDING (unapproved) Clip must not count.
        pending_clip = Clip(
            episode_id=episode.id, act_id=beat.scene.act.id, scene_id=beat.scene.id, beat_id=beat.id,
            clip_index=1, status=ClipStatus.REVIEW_PENDING, purpose="develop",
        )
        session.add(pending_clip)
        session.commit()
        from h3_studio.story.authority_service import StoryExecutionAuthority
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert plan.accepted_clip_count == 0


# 5. Deterministic recomputation: identical approved state -> identical
# runtime-first result (no persisted debt ledger).
def test_recomputation_is_deterministic(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=6000.0)
    _approve_clip(session_factory, episode_id, beat_id, 1)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        from h3_studio.story.authority_service import StoryExecutionAuthority
        plan1 = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        plan2 = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert plan1.status == plan2.status
        assert plan1.exit_eligible == plan2.exit_eligible
        assert plan1.codes == plan2.codes


# 6. Legacy fallback (runtime_first_pacing_enabled=False) reproduces the
# pre-C2 static-budget authority exactly.
def test_legacy_fallback_matches_pre_c2_static_authority(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=2, target_clip=3, max_clip=4, target_runtime_sec=6000.0)
    _approve_clip(session_factory, episode_id, beat_id, 1)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        from h3_studio.story.authority_service import StoryExecutionAuthority
        from h3_studio.story.pacing_authority import (
            approved_actual_events,
            build_beat_execution_plan,
        )

        accepted = [c for c in episode.clips if c.status.value == "ACCEPTED"]
        legacy_direct = build_beat_execution_plan(
            beat, accepted_clip_count=len(accepted),
            actual_events=approved_actual_events(accepted, beat.id),
            actual_exit_condition_met=False,
        )
        via_authority = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=False
        )
        assert legacy_direct.status == via_authority.status
        assert legacy_direct.exit_eligible == via_authority.exit_eligible


# 7. Active DialogueContinuationPlanRecord blocks EXIT even when runtime
# authority would otherwise say EXIT_ELIGIBLE.
def test_active_dialogue_continuation_blocks_exit(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=1, target_clip=1, max_clip=1, target_runtime_sec=6000.0)
    _approve_clip(session_factory, episode_id, beat_id, 1, exit_condition_met=True)
    with session_factory() as session:
        from h3_studio.db.models import DialogueContinuationPlanRecord

        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        record = DialogueContinuationPlanRecord(
            project_id=episode.project_id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-1", continuation_id="cont-1", source_dialogue_sha256="a" * 64,
            segment_count=2, current_segment_index=1, status="ACTIVE",
        )
        session.add(record)
        session.commit()

        from h3_studio.story.authority_service import StoryExecutionAuthority
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert plan.exit_eligible is False
        assert "RUNTIME_FIRST_EXIT_BLOCKED_BY_ACTIVE_CONTINUATION" in plan.codes


# 8. Static min/target/max_clip_budget remain readable, unmigrated,
# unchanged fields -- compatibility only, not live authority.
def test_static_budget_fields_remain_readable_and_unchanged(session_factory):
    episode_id, beat_id = _seed(session_factory, min_clip=1, target_clip=2, max_clip=2, target_runtime_sec=6000.0)
    _approve_clip(session_factory, episode_id, beat_id, 1)
    _approve_clip(session_factory, episode_id, beat_id, 2)
    with session_factory() as session:
        beat = session.get(BeatModel, beat_id)
        assert (beat.min_clip_budget, beat.target_clip_budget, beat.max_clip_budget) == (1, 2, 2)
