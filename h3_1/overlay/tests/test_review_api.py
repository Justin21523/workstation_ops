from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Candidate,
    Clip,
    Episode,
    Project,
    RenderJob,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ProductionStatus,
    RenderJobStatus,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(
    _application: FastAPI,
) -> RecoverySummary:
    return RecoverySummary(
        scanned=0,
        reconciled=0,
        unresolved=0,
        interrupted=0,
        failed=0,
        items=(),
    )


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "review-api.db"

    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{database_path}",
    )

    application = create_app(
        settings,
        startup_recovery=_no_startup_recovery,
    )

    Base.metadata.create_all(application.state.engine)

    return application


def _seed_review_project(
    application: FastAPI,
) -> dict[str, uuid.UUID]:
    with application.state.session_factory() as session:
        project = Project(
            name="Review Project",
            slug="review-project",
            description="Milestone 2 API test project",
        )

        episode = Episode(
            project=project,
            episode_number=1,
            title="Pilot",
            target_runtime_sec=600,
            production_status=ProductionStatus.REVIEW_PENDING,
        )

        clip1 = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
            purpose="Establish the characters.",
            actual_first_speaker="S1",
            actual_last_speaker="S2",
            accepted_at=datetime(2026, 8, 27, 1, 0, 0),
        )

        canonical = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            seed=101,
            video_context=None,
            audio_context=None,
            video_path=("projects/review/video/clip_001/candidate_001.mp4"),
            canonical_video_path=("videos/canonical/clip_00001.mp4"),
            approved_at=datetime(2026, 8, 27, 1, 5, 0),
        )

        clip1.canonical_candidate = canonical

        clip2 = Clip(
            episode=episode,
            clip_index=2,
            status=ClipStatus.REVIEW_PENDING,
            previous_canonical_clip=clip1,
            purpose="Continue from accepted Clip 1.",
            expected_first_speaker="S2",
            expected_last_speaker="S2",
        )

        rejected = Candidate(
            clip=clip2,
            candidate_number=1,
            status=CandidateStatus.REJECTED,
            seed=201,
            video_context=22,
            audio_context=22,
            video_path=("projects/review/video/clip_002/candidate_001.mp4"),
            rejection_reason="Wrong speaking mouth.",
            review_notes="Generate another candidate.",
            rejected_at=datetime(2026, 8, 27, 1, 10, 0),
        )

        review_pending = Candidate(
            clip=clip2,
            candidate_number=2,
            status=CandidateStatus.REVIEW_PENDING,
            parent_candidate=rejected,
            seed=202,
            video_context=22,
            audio_context=22,
            video_path=("projects/review/video/clip_002/candidate_002.mp4"),
            rendered_at=datetime(2026, 8, 27, 1, 15, 0),
        )

        render_job = RenderJob(
            candidate=review_pending,
            attempt_number=1,
            status=RenderJobStatus.SUCCEEDED,
            backend_key="comfyui.minimax_h3",
            external_job_id="prompt-review-002",
            progress=1.0,
            queued_at=datetime(2026, 8, 27, 1, 11, 0),
            submitted_at=datetime(2026, 8, 27, 1, 12, 0),
            started_at=datetime(2026, 8, 27, 1, 12, 30),
            completed_at=datetime(2026, 8, 27, 1, 15, 0),
        )

        episode.current_clip = clip2
        episode.last_canonical_clip = clip1

        session.add(project)
        session.commit()

        return {
            "project_id": project.id,
            "episode_id": episode.id,
            "clip1_id": clip1.id,
            "clip2_id": clip2.id,
            "canonical_candidate_id": canonical.id,
            "rejected_candidate_id": rejected.id,
            "review_candidate_id": review_pending.id,
            "render_job_id": render_job.id,
        }


def test_review_project_and_timeline_read_model(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)
    ids = _seed_review_project(application)

    with TestClient(application) as client:
        projects_response = client.get("/api/v1/review/projects")

        assert projects_response.status_code == 200

        projects = projects_response.json()

        assert len(projects) == 1
        assert projects[0]["id"] == str(ids["project_id"])
        assert projects[0]["name"] == "Review Project"
        assert projects[0]["episode_count"] == 1

        project_response = client.get(f"/api/v1/review/projects/{ids['project_id']}")

        assert project_response.status_code == 200

        project = project_response.json()

        assert project["id"] == str(ids["project_id"])
        assert len(project["episodes"]) == 1

        assert project["episodes"][0]["id"] == str(ids["episode_id"])

        assert project["episodes"][0]["clip_count"] == 2

        assert project["episodes"][0]["current_clip_id"] == str(ids["clip2_id"])

        assert project["episodes"][0]["last_canonical_clip_id"] == str(ids["clip1_id"])

        timeline_response = client.get(f"/api/v1/review/episodes/{ids['episode_id']}/timeline")

        assert timeline_response.status_code == 200

        timeline = timeline_response.json()

        assert timeline["id"] == str(ids["episode_id"])

        assert timeline["production_status"] == "REVIEW_PENDING"

        assert timeline["current_clip_id"] == str(ids["clip2_id"])

        assert timeline["last_canonical_clip_id"] == str(ids["clip1_id"])

        assert [clip["clip_index"] for clip in timeline["clips"]] == [1, 2]

        assert len(timeline["hierarchy"]) == 1
        assert timeline["hierarchy"][0]["title"] in ("LEGACY_UNRESOLVED", "Unassigned Act")
        assert timeline["metrics"]["planned_clips"] == 2
        assert timeline["metrics"]["accepted_clips"] == 1
        assert timeline["metrics"]["review_pending_clips"] == 1

        clip1 = timeline["clips"][0]

        assert clip1["status"] == "ACCEPTED"

        assert clip1["canonical_candidate_id"] == str(ids["canonical_candidate_id"])

        canonical_candidate = clip1["candidates"][0]

        assert canonical_candidate["status"] == "APPROVED"

        assert canonical_candidate["canonical_video_path"] == "videos/canonical/clip_00001.mp4"

        assert canonical_candidate["canonical_video_url"] == (
            f"/api/v1/review/candidates/{ids['canonical_candidate_id']}/video?variant=canonical"
        )

        assert canonical_candidate["rendered_video_url"] == (
            f"/api/v1/review/candidates/{ids['canonical_candidate_id']}/video?variant=rendered"
        )

        clip2 = timeline["clips"][1]

        assert clip2["status"] == "REVIEW_PENDING"

        assert clip2["canonical_candidate_id"] is None

        assert clip2["previous_canonical_clip_id"] == str(ids["clip1_id"])

        assert [candidate["candidate_number"] for candidate in clip2["candidates"]] == [1, 2]

        rejected = clip2["candidates"][0]

        assert rejected["id"] == str(ids["rejected_candidate_id"])

        assert rejected["status"] == "REJECTED"

        assert rejected["rejection_reason"] == "Wrong speaking mouth."

        review_pending = clip2["candidates"][1]

        assert review_pending["id"] == str(ids["review_candidate_id"])

        assert review_pending["status"] == "REVIEW_PENDING"

        assert review_pending["video_context"] == 22

        assert review_pending["audio_context"] == 22

        assert review_pending["rendered_video_url"] == (
            f"/api/v1/review/candidates/{ids['review_candidate_id']}/video?variant=rendered"
        )

        assert review_pending["canonical_video_url"] is None

        assert len(review_pending["render_jobs"]) == 1

        render_job = review_pending["render_jobs"][0]

        assert render_job["id"] == str(ids["render_job_id"])

        assert render_job["status"] == "SUCCEEDED"

        assert render_job["progress"] == 1.0

        assert render_job["external_job_id"] == "prompt-review-002"


def test_review_api_returns_404_for_missing_resources(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    missing_project = uuid.uuid4()
    missing_episode = uuid.uuid4()

    with TestClient(application) as client:
        project_response = client.get(f"/api/v1/review/projects/{missing_project}")

        timeline_response = client.get(f"/api/v1/review/episodes/{missing_episode}/timeline")

    assert project_response.status_code == 404

    assert project_response.json() == {"detail": "project does not exist"}

    assert timeline_response.status_code == 404

    assert timeline_response.json() == {"detail": "episode does not exist"}
