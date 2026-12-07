"""LF2-R4T-F14-Q3 -- BeatRuntimeEnvelope: hard_max/soft_max distinct
semantics and the shared active-continuation-obligation helper.

Before this batch, ``hard_max_runtime_sec`` was always a second copy of
``soft_max_runtime_sec`` (both ``max_clip_budget``-derived) and
``continuation_obligation_pending`` was always ``None``. An audit of every
consumer confirmed nothing in this repository assumes
``soft_max <= hard_max`` monotonicity, so ``hard_max_runtime_sec`` now
reports the true Episode-feasibility ceiling
(``approved_runtime_consumed_sec + discretionary_headroom_sec``) -- which can
legitimately fall below ``soft_max_runtime_sec`` when Episode headroom is
tight. That inversion is never silently swallowed: it is reported via
``soft_target_exceeds_episode_feasible_ceiling``/a
``SOFT_TARGET_EXCEEDS_EPISODE_FEASIBLE_CEILING`` reason.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Act, DialogueContinuationPlanRecord, Episode, Project, Scene
from h3_studio.db.models import Beat as BeatModel
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.story.authority_service import StoryExecutionAuthority
from h3_studio.story.pacing_authority import active_continuation_obligation_for_beat
from h3_studio.story.shadow_runtime_authority import evaluate_shadow_runtime_authority


@pytest.fixture()
def session_factory(tmp_path: Path):
    settings = AppSettings(
        environment="test", project_root=tmp_path,
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
    )
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    return create_session_factory(engine)


def _seed(session_factory, *, target_runtime_sec: float = 600.0, max_clip_budget: int = 2):
    with session_factory() as session:
        project = Project(name="Q3 Envelope", slug=f"q3env-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(
            project_id=project.id, episode_number=1, title="Q3 Envelope",
            target_runtime_sec=target_runtime_sec,
        )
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
            min_clip_budget=1, target_clip_budget=2, max_clip_budget=max_clip_budget,
        )
        session.add(beat)
        session.flush()
        session.commit()
        return episode.id, beat.id


def test_hard_max_is_episode_headroom_not_a_copy_of_soft_max(session_factory) -> None:
    episode_id, beat_id = _seed(session_factory, target_runtime_sec=6000.0, max_clip_budget=2)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=False
        )
        decision = evaluate_shadow_runtime_authority(
            episode, beat, live_plan=plan, workflow_role="START",
            start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25,
            session=session,
        )
        envelope = decision.envelope
        assert envelope is not None
        # Plenty of Episode headroom (6000s target, one small Beat) -- the
        # feasibility ceiling should be well above the static max_clip_budget
        # ceiling here, proving they are no longer numerically forced equal.
        assert envelope.hard_max_runtime_sec != envelope.soft_max_runtime_sec
        assert envelope.runtime_envelope_derivation["hard_max_runtime_sec"] == "EPISODE_HEADROOM_DERIVED"
        assert envelope.runtime_envelope_derivation["soft_max_runtime_sec"] == "LEGACY_CLIP_BUDGET_DERIVED"


def test_soft_target_exceeding_feasible_ceiling_is_explicitly_flagged(session_factory) -> None:
    """A near-exhausted Episode: soft_max (this Beat's own authored ceiling)
    can legitimately exceed the true feasibility ceiling. That inversion
    must be explicitly classified, never silently produced."""
    episode_id, beat_id = _seed(session_factory, target_runtime_sec=1.0, max_clip_budget=50)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=False
        )
        decision = evaluate_shadow_runtime_authority(
            episode, beat, live_plan=plan, workflow_role="START",
            start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25,
            session=session,
        )
        envelope = decision.envelope
        assert envelope is not None
        assert envelope.soft_target_exceeds_episode_feasible_ceiling is True
        assert envelope.hard_max_runtime_sec < envelope.soft_max_runtime_sec
        assert any("SOFT_TARGET_EXCEEDS_EPISODE_FEASIBLE_CEILING" in reason for reason in decision.reasons)


def test_continuation_obligation_pending_wired_from_shared_helper(session_factory) -> None:
    episode_id, beat_id = _seed(session_factory)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=False
        )

        # No active continuation yet.
        decision_before = evaluate_shadow_runtime_authority(
            episode, beat, live_plan=plan, workflow_role="START",
            start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25,
            session=session,
        )
        assert decision_before.envelope is not None
        assert decision_before.envelope.continuation_obligation_pending is False

        record = DialogueContinuationPlanRecord(
            project_id=episode.project_id, episode_id=episode.id, beat_id=beat.id,
            dramatic_unit_id="unit-1", continuation_id=str(uuid.uuid4()),
            source_dialogue_sha256="0" * 64, segment_count=2, current_segment_index=1,
            status="ACTIVE",
        )
        session.add(record)
        session.flush()

        decision_after = evaluate_shadow_runtime_authority(
            episode, beat, live_plan=plan, workflow_role="START",
            start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25,
            session=session,
        )
        assert decision_after.envelope is not None
        assert decision_after.envelope.continuation_obligation_pending is True
        # Same shared helper StoryExecutionAuthority's own EXIT decision uses.
        assert active_continuation_obligation_for_beat(session, beat.id) is True


def test_exit_evidence_tristate_never_fabricates_satisfied(session_factory) -> None:
    episode_id, beat_id = _seed(session_factory)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=False
        )
        decision = evaluate_shadow_runtime_authority(
            episode, beat, live_plan=plan, workflow_role="START",
            start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25,
            session=session,
        )
        assert decision.envelope is not None
        tristate = decision.envelope.exit_evidence_tristate()
        assert tristate["ACTIVE_CONTINUATION_OBLIGATION"] == "SATISFIED"
        for dimension in (
            "RELATIONSHIP_DELTA_COMPLETION",
            "INFORMATION_TRANSFER_COMPLETION",
            "STANDALONE_MANDATORY_DIALOGUE_OBLIGATION",
        ):
            assert tristate[dimension] == "NOT_AVAILABLE"
        assert set(tristate.values()) <= {"SATISFIED", "UNSATISFIED", "NOT_AVAILABLE"}


def test_exit_evidence_tristate_reports_not_available_without_session() -> None:
    from h3_studio.story.shadow_runtime_authority import BeatRuntimeEnvelope

    envelope = BeatRuntimeEnvelope(
        beat_id="b1", min_runtime_sec=1.0, preferred_runtime_sec=2.0,
        soft_max_runtime_sec=3.0, hard_max_runtime_sec=3.0,
        approved_runtime_consumed_sec=0.0, required_events_remaining_count=0,
        exit_condition_met=True, episode_remaining_runtime_sec=10.0,
        future_beats_minimum_reserved_sec=0.0, discretionary_headroom_sec=10.0,
        workflow_role="START", continuation_obligation_pending=None,
    )
    tristate = envelope.exit_evidence_tristate()
    assert tristate["ACTIVE_CONTINUATION_OBLIGATION"] == "NOT_AVAILABLE"


def test_act_and_scene_runtime_targets_are_not_live_allocation_authority(session_factory) -> None:
    """LF2-R4T-F14-Q3 sec.8: Act/Scene.target_runtime_sec are real authored
    fields but EpisodeRuntimeAllocator.allocate() never reads them --
    changing them must not change the allocation result at all."""
    from h3_studio.story.runtime_budget import (
        ACT_RUNTIME_TARGET_AUTHORITY,
        SCENE_RUNTIME_TARGET_AUTHORITY,
        EpisodeRuntimeAllocator,
    )

    assert ACT_RUNTIME_TARGET_AUTHORITY == "AVAILABLE_BUT_NOT_LIVE"
    assert SCENE_RUNTIME_TARGET_AUTHORITY == "AVAILABLE_BUT_NOT_LIVE"

    episode_id, _beat_id = _seed(session_factory)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        allocator = EpisodeRuntimeAllocator()
        before = allocator.allocate(
            episode, start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25
        )
        for act in episode.acts:
            act.target_runtime_sec = 999999.0
            for scene in act.scenes:
                scene.target_runtime_sec = 999999.0
        session.flush()
        after = allocator.allocate(
            episode, start_effective_duration_sec=5.166667, continuation_effective_duration_sec=4.25
        )
        assert before["estimated_total_clip_count"] == after["estimated_total_clip_count"]
        assert before["predicted_final_runtime_sec"] == after["predicted_final_runtime_sec"]


def test_active_continuation_helper_is_conservative_without_a_session() -> None:
    """The shared helper itself returns False (never blocks EXIT) when no
    session is available -- matching the pre-Q3 EXIT-blocking behavior
    exactly. BeatRuntimeEnvelope's own continuation_obligation_pending field
    is the layer that additionally distinguishes "checked and false" from
    "never checked" (None) -- see evaluate_shadow_runtime_authority."""
    assert active_continuation_obligation_for_beat(None, uuid.uuid4()) is False
