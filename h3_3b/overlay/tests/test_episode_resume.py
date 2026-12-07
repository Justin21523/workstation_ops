from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest
from _valid_contract_fixture import (
    mock_workflow_injector,
    valid_contract_kwargs,
)
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    WorkflowProfile,
)
from h3_studio.db.session import (
    create_database_engine,
    create_session_factory,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceSlotKind,
    WorkflowMode,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.episode_resume import (
    EpisodeResumeError,
    resolve_episode_resume_point,
)
from h3_studio.workflows.injector import (
    ReferenceInjection,
)


def test_episode_without_canonical_state_resumes_at_clip_one(
    session: Session,
) -> None:
    project = Project(
        name="Fresh Episode",
        slug="resume-fresh",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    # Deliberately create a later Clip and point current_clip at it.
    # current_clip is operational UI state, not canonical resume authority.
    stale_current = Clip(
        episode=episode,
        clip_index=4,
        status=ClipStatus.PLANNED,
    )

    session.add(project)
    session.flush()

    episode.current_clip = stale_current
    session.commit()

    point = resolve_episode_resume_point(
        session,
        episode.id,
    )

    assert point.next_clip_index == 1
    assert point.resume_clip_id is None
    assert point.last_canonical_clip_id is None
    assert point.last_canonical_candidate_id is None
    assert point.canonical_latent_path is None
    assert point.actual_ending_state == {}


def test_resume_uses_only_episode_last_canonical_candidate(
    session: Session,
) -> None:
    project = Project(
        name="Canonical Resume",
        slug="resume-canonical",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"story_state": {"goal": "clip one complete"}},
    )
    candidate1 = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        latent_path="mutable/clip1.safetensors",
        canonical_latent_path="/canonical/clip_000001.safetensors",
    )
    clip1.canonical_candidate = candidate1

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.ACCEPTED,
        previous_canonical_clip=clip1,
        actual_ending_state_json={
            "story_state": {"goal": "continue from approved Candidate 2"},
            "mouth_state": "closed",
        },
    )

    rejected = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.REJECTED,
        latent_path="mutable/rejected-candidate.safetensors",
    )
    approved = Candidate(
        clip=clip2,
        candidate_number=2,
        status=CandidateStatus.APPROVED,
        latent_path="mutable/approved-candidate.safetensors",
        canonical_latent_path="/canonical/clip_000002.safetensors",
    )
    clip2.canonical_candidate = approved

    clip3 = Clip(
        episode=episode,
        clip_index=3,
        status=ClipStatus.PROMPT_READY,
        previous_canonical_clip=clip2,
    )

    # A rejected attempt exists on the resume Clip itself.
    rejected_clip3 = Candidate(
        clip=clip3,
        candidate_number=1,
        status=CandidateStatus.REJECTED,
        latent_path="mutable/clip3-rejected.safetensors",
    )

    session.add(project)
    session.flush()

    episode.last_canonical_clip = clip2
    episode.current_clip = clip3
    session.commit()

    point = resolve_episode_resume_point(
        session,
        episode.id,
    )

    assert point.next_clip_index == 3
    assert point.resume_clip_id == clip3.id

    assert point.last_canonical_clip_id == clip2.id
    assert point.last_canonical_candidate_id == approved.id

    assert point.last_canonical_candidate_id != rejected.id
    assert point.last_canonical_candidate_id != rejected_clip3.id

    assert point.canonical_latent_path == ("/canonical/clip_000002.safetensors")
    assert point.canonical_latent_path != approved.latent_path
    assert point.canonical_latent_path != rejected.latent_path

    assert point.actual_ending_state == {
        "story_state": {"goal": "continue from approved Candidate 2"},
        "mouth_state": "closed",
    }


def test_resume_rejects_existing_next_clip_with_wrong_previous_source(
    session: Session,
) -> None:
    project = Project(
        name="Broken Resume",
        slug="resume-wrong-previous",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"state": "clip1"},
    )
    candidate1 = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        canonical_latent_path="/canonical/clip_000001.safetensors",
    )
    clip1.canonical_candidate = candidate1

    clip2 = Clip(
        episode=episode,
        clip_index=2,
        status=ClipStatus.ACCEPTED,
        previous_canonical_clip=clip1,
        actual_ending_state_json={"state": "clip2"},
    )
    candidate2 = Candidate(
        clip=clip2,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        canonical_latent_path="/canonical/clip_000002.safetensors",
    )
    clip2.canonical_candidate = candidate2

    clip3 = Clip(
        episode=episode,
        clip_index=3,
        status=ClipStatus.PROMPT_READY,
        # Intentionally wrong: points to Clip 1 instead of Clip 2.
        previous_canonical_clip=clip1,
    )

    session.add(project)
    session.flush()

    episode.last_canonical_clip = clip2
    episode.current_clip = clip3
    session.commit()

    with pytest.raises(
        EpisodeResumeError,
        match="explicitly reference",
    ):
        resolve_episode_resume_point(
            session,
            episode.id,
        )


def test_resume_requires_promoted_canonical_latent(
    session: Session,
) -> None:
    project = Project(
        name="Mutable Latent",
        slug="resume-mutable-latent",
    )
    episode = Episode(
        project=project,
        episode_number=1,
        title="Episode",
    )

    clip1 = Clip(
        episode=episode,
        clip_index=1,
        status=ClipStatus.ACCEPTED,
        actual_ending_state_json={"state": "approved"},
    )
    candidate = Candidate(
        clip=clip1,
        candidate_number=1,
        status=CandidateStatus.APPROVED,
        # Mutable render-time path exists, but promoted canonical path does not.
        latent_path="mutable/render-slot.safetensors",
        canonical_latent_path=None,
    )
    clip1.canonical_candidate = candidate

    session.add(project)
    session.flush()

    episode.last_canonical_clip = clip1
    session.commit()

    with pytest.raises(
        EpisodeResumeError,
        match="promoted canonical latent",
    ):
        resolve_episode_resume_point(
            session,
            episode.id,
        )


def test_resume_survives_database_close_and_reopen(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="episode-resume.db",
    )

    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)

    with factory() as session:
        project = Project(
            name="Persistent Resume",
            slug="resume-persistent",
        )
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode",
        )

        clip1 = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
            actual_ending_state_json={"story": "actual approved ending"},
        )
        rejected = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.REJECTED,
            latent_path="mutable/rejected.safetensors",
        )
        approved = Candidate(
            clip=clip1,
            candidate_number=2,
            status=CandidateStatus.APPROVED,
            latent_path="mutable/approved.safetensors",
            canonical_latent_path="/canonical/clip_000001.safetensors",
        )
        clip1.canonical_candidate = approved

        clip2 = Clip(
            episode=episode,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip=clip1,
        )

        session.add(project)
        session.flush()

        episode.last_canonical_clip = clip1
        episode.current_clip = clip2
        session.commit()

        episode_id = episode.id
        clip1_id = clip1.id
        clip2_id = clip2.id
        rejected_id = rejected.id
        approved_id = approved.id

    # Simulate process loss: discard all ORM/session memory.
    engine.dispose()

    restarted_engine = create_database_engine(settings)
    restarted_factory = create_session_factory(restarted_engine)

    with restarted_factory() as restarted_session:
        point = resolve_episode_resume_point(
            restarted_session,
            episode_id,
        )

        assert point.next_clip_index == 2
        assert point.resume_clip_id == clip2_id
        assert point.last_canonical_clip_id == clip1_id
        assert point.last_canonical_candidate_id == approved_id
        assert point.last_canonical_candidate_id != rejected_id
        assert point.canonical_latent_path == ("/canonical/clip_000001.safetensors")
        assert point.actual_ending_state == {"story": "actual approved ending"}

    restarted_engine.dispose()


def test_restart_resume_generation_loads_only_last_canonical_candidate(
    tmp_path: Path,
) -> None:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_filename="resume-generation-bridge.db",
    )

    canonical_dir = tmp_path / "canonical"
    canonical_dir.mkdir()

    clip1_canonical_latent = canonical_dir / "clip_000001.safetensors"
    clip2_canonical_latent = canonical_dir / "clip_000002.safetensors"

    clip1_canonical_latent.write_bytes(b"clip-1-approved")
    clip2_canonical_latent.write_bytes(b"clip-2-candidate-2-approved")

    rejected_clip2_latent = tmp_path / "mutable" / "clip2-candidate-1-rejected.safetensors"

    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    factory = create_session_factory(engine)

    with factory() as session:
        project = Project(
            name="Resume Generation Bridge",
            slug="resume-generation-bridge",
        )
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode",
        )

        clip1 = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
            actual_ending_state_json={"story": "clip 1 approved ending"},
        )
        clip1_candidate = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            latent_path="mutable/clip1-render-slot.safetensors",
            canonical_latent_path=str(clip1_canonical_latent),
        )
        clip1.canonical_candidate = clip1_candidate

        clip2 = Clip(
            episode=episode,
            clip_index=2,
            status=ClipStatus.ACCEPTED,
            previous_canonical_clip=clip1,
            actual_ending_state_json={
                "story": "continue from Candidate 2",
                "speaker_state": "handoff complete",
            },
        )

        rejected_candidate = Candidate(
            clip=clip2,
            candidate_number=1,
            status=CandidateStatus.REJECTED,
            latent_path=str(rejected_clip2_latent),
        )
        approved_candidate = Candidate(
            clip=clip2,
            candidate_number=2,
            status=CandidateStatus.APPROVED,
            latent_path="mutable/clip2-render-slot.safetensors",
            canonical_latent_path=str(clip2_canonical_latent),
        )
        clip2.canonical_candidate = approved_candidate

        clip3 = Clip(
            episode=episode,
            clip_index=3,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip=clip2,
        )

        profile = WorkflowProfile(
            project=project,
            key="h3_continue_voicelock_22_22",
            display_name="H3 CONTINUE Voice Lock 22/22",
            backend_key="comfyui.minimax_h3",
            mode=WorkflowMode.CONTINUE,
            version=1,
            capabilities_json={
                "supports_start": False,
                "supports_continue": True,
                "supports_motion_context": True,
            },
        )

        session.add(project)
        session.flush()

        episode.last_canonical_clip = clip2
        episode.current_clip = clip3
        session.commit()

        episode_id = episode.id
        clip2_id = clip2.id
        clip3_id = clip3.id
        rejected_candidate_id = rejected_candidate.id
        approved_candidate_id = approved_candidate.id
        profile_id = profile.id

    # Simulate backend/process loss. No ORM identity-map state survives.
    engine.dispose()

    restarted_engine = create_database_engine(settings)
    restarted_factory = create_session_factory(restarted_engine)

    with restarted_factory() as session:
        resume_point = resolve_episode_resume_point(
            session,
            episode_id,
        )

        assert resume_point.next_clip_index == 3
        assert resume_point.resume_clip_id == clip3_id

        assert resume_point.last_canonical_clip_id == clip2_id
        assert resume_point.last_canonical_candidate_id == approved_candidate_id
        assert resume_point.last_canonical_candidate_id != rejected_candidate_id

        assert resume_point.canonical_latent_path == str(clip2_canonical_latent)

        injector = mock_workflow_injector(
            workflow_mode="CONTINUE", video_context=22, audio_context=22,
        )

        assert resume_point.resume_clip_id is not None

        prepared = prepare_candidate_generation(
            session,
            injector,
            CandidateGenerationRequest(
                clip_id=resume_point.resume_clip_id,
                workflow_profile_id=profile_id,
                seed=303,
                output_prefix=("projects/demo/video/clip_003/candidate_001"),
                latent_prefix="projects/demo/latent/clip",
                references=(
                    ReferenceInjection(
                        slot_kind=ReferenceSlotKind.PICTURE,
                        slot_index=1,
                        input_path="project/subject_v1.png",
                    ),
                ),
                **valid_contract_kwargs(
                    workflow_role="CONTINUE",
                    previous_ending={
                        "description": "Clip 2's approved ending holds, calm harbor light.",
                        "environment_state": {"lighting": "calm harbor light"},
                        "evidence": {
                            "rendered_video_sha256": "v" * 64,
                            "final_frame_sha256": "f" * 64,
                        },
                    },
                ),
            ),
        )

        injector.build.assert_called_once()

        build_request = injector.build.call_args.args[0]

        # The actual generation bridge must use Clip 2, not any
        # "latest" Candidate or mutable latent slot.
        assert build_request.clip_index == 3
        assert build_request.previous_clip_index == 2

        assert build_request.previous_canonical_latent == (clip2_canonical_latent)

        assert build_request.previous_canonical_latent != (rejected_clip2_latent)

        # The newly prepared Candidate belongs to the resumed Clip 3.
        assert prepared.candidate.clip_id == clip3_id
        assert prepared.candidate.candidate_number == 1
        assert prepared.candidate.status is CandidateStatus.PREPARED

        assert prepared.candidate.video_context == 22
        assert prepared.candidate.audio_context == 22

    restarted_engine.dispose()


def test_readiness_console_exceptions_are_observable(session: Session, monkeypatch) -> None:
    from fastapi import Request

    from h3_studio.api.routes.pipeline import get_production_readiness_console

    project = Project(name="Test Console", slug="test-console")
    episode = Episode(project=project, episode_number=1, title="Pilot")
    session.add(project)
    session.flush()

    mock_request = Mock(spec=Request)
    mock_request.app = Mock()
    mock_request.app.state = Mock()
    mock_request.app.state.session_factory = lambda: session
    mock_request.app.state.settings = Mock()

    def mock_resolve(*args, **kwargs):
        raise AttributeError("Simulated programmer error")

    monkeypatch.setattr(
        "h3_studio.production.next_target.resolve_next_production_target", mock_resolve
    )

    with pytest.raises(AttributeError, match="Simulated programmer error"):
        get_production_readiness_console(episode.id, mock_request)
