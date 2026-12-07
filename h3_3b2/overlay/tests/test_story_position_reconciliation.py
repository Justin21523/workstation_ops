from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Act, Base, Beat, Candidate, Clip, Episode, Project, Scene
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.production.story_position import (
    StoryPositionReconciliationError,
    reconcile_clip_story_position,
)


@pytest.fixture()
def session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def _hierarchy(session: Session, *, episode: Episode, prefix: str) -> Beat:
    act = Act(episode=episode, sequence_number=len(episode.acts) + 1, title=f"{prefix} Act")
    session.add(act)
    session.flush()
    scene = Scene(act=act, sequence_number=1, title=f"{prefix} Scene")
    session.add(scene)
    session.flush()
    beat = Beat(scene=scene, sequence_number=1, title=f"{prefix} Beat")
    session.add(beat)
    session.flush()
    return beat


def _base(session: Session) -> tuple[Project, Episode, Beat, Beat]:
    project = Project(name="Story position", slug=f"story-position-{uuid.uuid4().hex[:8]}")
    session.add(project)
    session.flush()
    episode = Episode(project=project, episode_number=1, title="Episode", target_runtime_sec=600)
    session.add(episode)
    session.flush()
    own = _hierarchy(session, episode=episode, prefix="Own")
    other_episode = Episode(project=project, episode_number=2, title="Other", target_runtime_sec=600)
    session.add(other_episode)
    session.flush()
    foreign = _hierarchy(session, episode=other_episode, prefix="Foreign")
    return project, episode, own, foreign


def _clip(session: Session, episode: Episode, beat: Beat, *, status: ClipStatus = ClipStatus.PROMPT_READY) -> Clip:
    clip = Clip(
        episode=episode, act_id=beat.scene.act_id, scene_id=beat.scene_id,
        beat_id=beat.id, clip_index=1, status=status, purpose="test",
        expected_ending_state_json={"keep": True},
        actual_ending_state_json={"observed": True},
    )
    session.add(clip)
    session.flush()
    return clip


def test_valid_same_episode_is_idempotent(session: Session) -> None:
    _, episode, beat, _ = _base(session)
    clip = _clip(session, episode, beat)
    result = reconcile_clip_story_position(session, clip_id=clip.id, target_beat_id=beat.id)
    assert result.changed is False
    assert result.classification == "ALREADY_TARGET_POSITION"


def test_cross_episode_position_repairs_and_preserves_render_truth(session: Session) -> None:
    _, episode, own, foreign = _base(session)
    clip = _clip(session, episode, own, status=ClipStatus.ACCEPTED)
    candidate = Candidate(
        clip_id=clip.id, candidate_number=1, status=CandidateStatus.APPROVED,
        final_prompt="immutable", latent_path="/tmp/latent", canonical_latent_path="/tmp/latent",
        seed=1, workflow_profile_version=1,
    )
    clip.act_id, clip.scene_id, clip.beat_id = foreign.scene.act_id, foreign.scene_id, foreign.id
    clip.canonical_candidate_id = candidate.id
    session.add(candidate)
    session.flush()
    before = (clip.status, clip.canonical_candidate_id, candidate.final_prompt, clip.actual_ending_state_json)
    result = reconcile_clip_story_position(session, clip_id=clip.id, target_beat_id=own.id)
    assert result.changed is True
    session.refresh(clip)
    assert (clip.act_id, clip.scene_id, clip.beat_id) == (own.scene.act_id, own.scene_id, own.id)
    assert (clip.status, clip.canonical_candidate_id, candidate.final_prompt, clip.actual_ending_state_json) == before


def test_foreign_target_is_rejected(session: Session) -> None:
    _, episode, own, foreign = _base(session)
    clip = _clip(session, episode, own)
    with pytest.raises(StoryPositionReconciliationError, match="EPISODE_MISMATCH"):
        reconcile_clip_story_position(session, clip_id=clip.id, target_beat_id=foreign.id)


def test_arbitrary_valid_reposition_is_rejected(session: Session) -> None:
    _, episode, first, _ = _base(session)
    second_act = Act(episode=episode, sequence_number=2, title="Second Act")
    session.add(second_act)
    session.flush()
    second_scene = Scene(act=second_act, sequence_number=1, title="Second Scene")
    session.add(second_scene)
    session.flush()
    second = Beat(scene=second_scene, sequence_number=1, title="Second Beat")
    session.add(second)
    session.flush()
    clip = _clip(session, episode, first)
    with pytest.raises(StoryPositionReconciliationError, match="REWRITE_FORBIDDEN"):
        reconcile_clip_story_position(session, clip_id=clip.id, target_beat_id=second.id)


def test_broken_position_repairs_without_duplicate_clip(session: Session) -> None:
    _, episode, own, _ = _base(session)
    clip = _clip(session, episode, own)
    clip.act_id = None
    clip.scene_id = None
    clip.beat_id = None
    session.flush()
    before = session.scalar(select(Clip).where(Clip.episode_id == episode.id))
    reconcile_clip_story_position(session, clip_id=clip.id, target_beat_id=own.id)
    after = session.scalars(select(Clip).where(Clip.episode_id == episode.id)).all()
    assert len(after) == 1
    assert before is not None and after[0].id == before.id
    assert (after[0].act_id, after[0].scene_id, after[0].beat_id) == (own.scene.act_id, own.scene_id, own.id)


def test_mismatched_hierarchy_is_rejected_without_mutation(session: Session) -> None:
    _, episode, own, _ = _base(session)
    clip = _clip(session, episode, own)
    own.scene.act_id = uuid.uuid4()
    session.flush()
    with pytest.raises(StoryPositionReconciliationError, match="HIERARCHY"):
        reconcile_clip_story_position(session, clip_id=clip.id, target_beat_id=own.id)
