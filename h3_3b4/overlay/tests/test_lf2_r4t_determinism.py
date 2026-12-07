from __future__ import annotations

import uuid

from h3_studio.db.models import Candidate, Clip, Episode, Project
from h3_studio.domain.enums import CandidateStatus, ClipStatus
from h3_studio.notifications import enqueue_candidate_review_pending
from h3_studio.story.temporal import EnvironmentContinuityState, validate_same_scene_continuity


def test_review_pending_event_is_scoped_and_idempotent(session):
    project = Project(name="Project A", slug=f"project-a-{uuid.uuid4().hex}")
    episode = Episode(project=project, episode_number=1, title="Episode A")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
    candidate = Candidate(clip=clip, candidate_number=1, status=CandidateStatus.REVIEW_PENDING)
    session.add_all([project, episode, clip, candidate])
    session.flush()

    first = enqueue_candidate_review_pending(session, candidate, body="ready")
    second = enqueue_candidate_review_pending(session, candidate, body="ready")
    assert first.id == second.id
    assert first.project_id == project.id
    assert first.episode_id == episode.id
    assert first.clip_id == clip.id
    assert first.candidate_id == candidate.id
    assert first.event_key == f"candidate:{candidate.id}:review_pending:v1"


def test_temporal_continuity_blocks_unapproved_day_night_jump():
    previous = EnvironmentContinuityState(
        location="harbor",
        time_of_day="golden afternoon",
        lighting_phase="golden hour",
        weather="clear",
    )
    errors = validate_same_scene_continuity(
        previous,
        "The same character remains at the harbor; the scene becomes midnight and moonlit.",
    )
    assert any(error.startswith("TEMPORAL_CONTINUITY_BREAK") for error in errors)


def test_temporal_transition_requires_explicit_story_authority():
    previous = EnvironmentContinuityState(time_of_day="afternoon")
    assert validate_same_scene_continuity(previous, "The scene becomes night.")
    assert validate_same_scene_continuity(previous, "The scene becomes night.", transition_authorized=True) == []
