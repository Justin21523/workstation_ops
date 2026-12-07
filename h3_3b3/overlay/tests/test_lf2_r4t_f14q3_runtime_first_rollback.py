"""LF2-R4T-F14-Q3 -- runtime-first rollback-coverage hardening.

Q2P-R2's audit confirmed several production callers silently defaulted
``runtime_first_enabled=True`` regardless of the central
``AppSettings.runtime_first_pacing_enabled`` rollback flag, and one caller
(review.py) always got legacy behavior because it omitted ``episode=``. This
closes both classes of defect: the three core authority functions no longer
accept a silent default at all (Python raises ``TypeError`` if a caller
forgets), and ``StoryExecutionAuthority.beat_plan`` fails loudly
(``RuntimeAuthorityContractViolation``) if a caller asks for runtime-first
without supplying the Episode it requires, instead of silently downgrading.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings, resolve_runtime_first_enabled
from h3_studio.db.base import Base
from h3_studio.db.models import Act, Episode, Project, Scene
from h3_studio.db.models import Beat as BeatModel
from h3_studio.db.session import create_database_engine, create_session_factory
from h3_studio.story.authority_service import (
    RuntimeAuthorityContractViolation,
    StoryExecutionAuthority,
)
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


def _seed(session_factory):
    with session_factory() as session:
        project = Project(name="Q3 Test", slug=f"q3-{uuid.uuid4().hex[:8]}")
        session.add(project)
        session.flush()
        episode = Episode(project_id=project.id, episode_number=1, title="Q3 Test", target_runtime_sec=600.0)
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
            min_clip_budget=1, target_clip_budget=2, max_clip_budget=2,
        )
        session.add(beat)
        session.flush()
        session.commit()
        return episode.id, beat.id


class _FakeSettingsWithFlag:
    def __init__(self, value: bool) -> None:
        self.runtime_first_pacing_enabled = value


class _FakeSettingsWithoutFlag:
    """Deliberately missing the attribute -- must fail loudly, never guess."""


def test_resolve_runtime_first_enabled_reads_real_settings() -> None:
    assert resolve_runtime_first_enabled(_FakeSettingsWithFlag(True)) is True
    assert resolve_runtime_first_enabled(_FakeSettingsWithFlag(False)) is False


def test_resolve_runtime_first_enabled_fails_loud_on_missing_attribute() -> None:
    with pytest.raises(ValueError, match="RUNTIME_FIRST_ENABLED_UNRESOLVABLE"):
        resolve_runtime_first_enabled(_FakeSettingsWithoutFlag())


def test_the_three_core_functions_reject_omitted_flag_at_call_time(session_factory) -> None:
    """No silent `= True` default survives anywhere in this call chain --
    Python's own TypeError is the loudest possible failure mode."""
    episode_id, beat_id = _seed(session_factory)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(BeatModel, beat_id)

        with pytest.raises(TypeError):
            resolve_story_progress(episode)  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            resolve_story_position_for_next_clip(episode)  # type: ignore[call-arg]
        with pytest.raises(TypeError):
            StoryExecutionAuthority.beat_plan(beat, episode.clips, session=session)  # type: ignore[call-arg]


def test_beat_plan_fails_loud_when_runtime_first_true_without_episode(session_factory) -> None:
    """The review.py rollback-coverage gap: runtime_first_enabled=True must
    never silently downgrade to legacy just because episode was omitted."""
    episode_id, beat_id = _seed(session_factory)
    with session_factory() as session:
        beat = session.get(BeatModel, beat_id)
        episode = session.get(Episode, episode_id)
        with pytest.raises(RuntimeAuthorityContractViolation, match="RUNTIME_FIRST_WITHOUT_EPISODE"):
            StoryExecutionAuthority.beat_plan(
                beat, episode.clips, session=session, episode=None, runtime_first_enabled=True
            )


def test_beat_plan_legacy_explicit_false_never_raises_without_episode(session_factory) -> None:
    """A caller that genuinely wants legacy behavior says so explicitly with
    runtime_first_enabled=False -- that must keep working, episode=None or
    not."""
    episode_id, beat_id = _seed(session_factory)
    with session_factory() as session:
        beat = session.get(BeatModel, beat_id)
        episode = session.get(Episode, episode_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=None, runtime_first_enabled=False
        )
        assert plan is not None
        assert "RUNTIME_FIRST_EXIT_ELIGIBLE" not in plan.codes
        assert "RUNTIME_FIRST_CONTINUE" not in plan.codes


def test_beat_plan_runtime_first_true_with_episode_never_raises(session_factory) -> None:
    episode_id, beat_id = _seed(session_factory)
    with session_factory() as session:
        beat = session.get(BeatModel, beat_id)
        episode = session.get(Episode, episode_id)
        plan = StoryExecutionAuthority.beat_plan(
            beat, episode.clips, session=session, episode=episode, runtime_first_enabled=True
        )
        assert plan is not None


def test_review_timeline_route_resolves_central_flag_not_always_legacy(session_factory) -> None:
    """LF2-R4T-F14-Q3: review.py's timeline previously always computed the
    legacy plan (episode= was omitted) regardless of the central rollback
    flag. Confirm the fixed _timeline_hierarchy now produces a
    runtime-first-decided code when the flag is True, and none when False."""
    from h3_studio.api.routes.review import _timeline_hierarchy

    episode_id, _beat_id = _seed(session_factory)
    with session_factory() as session:
        episode = session.get(Episode, episode_id)

        hierarchy_on = _timeline_hierarchy(episode, [], None, runtime_first_enabled=True)
        hierarchy_off = _timeline_hierarchy(episode, [], None, runtime_first_enabled=False)

        def _all_pacing_codes(hierarchy: list) -> list[str]:
            codes: list[str] = []
            for act in hierarchy:
                for scene in act.children:
                    for beat in scene["beats"]:
                        codes.extend(beat["pacing_codes"])
            return codes

        codes_on = _all_pacing_codes(hierarchy_on)
        codes_off = _all_pacing_codes(hierarchy_off)
        assert any(code.startswith("RUNTIME_FIRST_") for code in codes_on)
        assert not any(code.startswith("RUNTIME_FIRST_") for code in codes_off)
