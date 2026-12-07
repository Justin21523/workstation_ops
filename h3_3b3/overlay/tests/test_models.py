from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    Project,
    Reference,
    ReferenceBinding,
    RenderJob,
    Scene,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    WorkflowMode,
)
from h3_studio.domain.invariants import next_candidate_number


def make_project_graph(session: Session) -> tuple[Project, Episode, Clip]:
    project = Project(name="Flexible Project", slug="flexible-project")
    episode = Episode(project=project, episode_number=1, title="Pilot")
    act = Act(episode=episode, sequence_number=1, title="Setup")
    scene = Scene(act=act, sequence_number=1, title="Workshop")
    beat = Beat(scene=scene, sequence_number=1, title="A new problem appears")
    clip = Clip(
        episode=episode,
        act=act,
        scene=scene,
        beat=beat,
        clip_index=1,
        purpose="Establish the problem",
    )
    session.add(project)
    session.flush()
    return project, episode, clip


def test_story_hierarchy_and_candidate_numbering(session: Session) -> None:
    _project, episode, clip = make_project_graph(session)
    assert next_candidate_number(session, clip.id) == 1

    first = Candidate(clip=clip, candidate_number=1)
    session.add(first)
    session.flush()

    assert next_candidate_number(session, clip.id) == 2
    assert episode.clips[0].beat is not None
    assert episode.clips[0].beat.title == "A new problem appears"


def test_candidate_number_is_unique_per_clip(session: Session) -> None:
    _project, _episode, clip = make_project_graph(session)
    session.add_all(
        [
            Candidate(clip=clip, candidate_number=1),
            Candidate(clip=clip, candidate_number=1),
        ]
    )

    with pytest.raises(IntegrityError):
        session.flush()


def test_sqlite_foreign_keys_are_enabled(session: Session) -> None:
    assert session.scalar(text("PRAGMA foreign_keys")) == 1


def test_generic_reference_bindings_and_workflow_capabilities(session: Session) -> None:
    project = Project(name="Ensemble", slug="ensemble")
    profile = WorkflowProfile(
        project=project,
        key="h3-continue",
        display_name="H3 Continue",
        backend_key="comfyui.minimax_h3",
        mode=WorkflowMode.CONTINUE,
        capabilities_json={
            "picture_slots": 9,
            "video_slots": 3,
            "audio_slots": 3,
            "paired_video_audio_slots": 3,
            "supports_continue": True,
            "supports_motion_context": True,
        },
    )
    portrait = Reference(
        project=project,
        key="navigator-portrait",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="references/navigator.png",
    )
    voice = Reference(
        project=project,
        key="navigator-voice",
        media_type=ReferenceMediaType.AUDIO,
        source_uri="references/navigator.wav",
    )
    style = Reference(
        project=project,
        key="watercolor-style",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="references/style.png",
    )
    motion = Reference(
        project=project,
        key="camera-motion",
        media_type=ReferenceMediaType.VIDEO_AUDIO,
        source_uri="references/motion.mp4",
        paired_audio_uri="references/motion.wav",
    )
    engineer = Reference(
        project=project,
        key="engineer-portrait",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="references/engineer.png",
    )
    observer = Reference(
        project=project,
        key="observer-portrait",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="references/observer.png",
    )
    portrait.bindings.append(
        ReferenceBinding(
            workflow_profile=profile,
            subject_key="subject-navigator",
            speaker_key="speaker-navigator",
            entity_label="Navigator",
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=1,
        )
    )
    voice.bindings.append(
        ReferenceBinding(
            workflow_profile=profile,
            subject_key="subject-navigator",
            speaker_key="speaker-navigator",
            slot_kind=ReferenceSlotKind.AUDIO,
            slot_index=1,
        )
    )
    style.bindings.append(
        ReferenceBinding(
            workflow_profile=profile,
            entity_label="Watercolor style",
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=7,
        )
    )
    motion.bindings.append(
        ReferenceBinding(
            workflow_profile=profile,
            entity_label="Camera motion and soundtrack",
            slot_kind=ReferenceSlotKind.VIDEO_AUDIO,
            slot_index=2,
        )
    )
    engineer.bindings.append(
        ReferenceBinding(
            workflow_profile=profile,
            subject_key="subject-engineer",
            speaker_key="speaker-engineer",
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=2,
        )
    )
    observer.bindings.append(
        ReferenceBinding(
            workflow_profile=profile,
            subject_key="subject-observer",
            speaker_key="speaker-observer",
            slot_kind=ReferenceSlotKind.PICTURE,
            slot_index=3,
        )
    )
    session.add(project)
    session.flush()

    assert len(project.references) == 6
    assert {
        portrait.bindings[0].subject_key,
        engineer.bindings[0].subject_key,
        observer.bindings[0].subject_key,
    } == {"subject-navigator", "subject-engineer", "subject-observer"}
    assert style.bindings[0].subject_key is None
    assert motion.paired_audio_uri is not None
    assert profile.capabilities_json["picture_slots"] == 9


def test_render_job_progress_constraint(session: Session) -> None:
    _project, _episode, clip = make_project_graph(session)
    candidate = Candidate(clip=clip, candidate_number=1, status=CandidateStatus.QUEUED)
    session.add(
        RenderJob(
            candidate=candidate,
            attempt_number=1,
            backend_key="comfyui.minimax_h3",
            progress=1.5,
        )
    )

    with pytest.raises(IntegrityError):
        session.flush()
