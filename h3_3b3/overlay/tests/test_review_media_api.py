from __future__ import annotations

import uuid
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
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import (
    RecoverySummary,
)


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


def _make_app(
    tmp_path: Path,
) -> FastAPI:
    database_path = tmp_path / "review-media.db"

    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=(tmp_path / "comfyui-output"),
    )

    application = create_app(
        settings,
        startup_recovery=_no_startup_recovery,
    )

    Base.metadata.create_all(application.state.engine)

    return application


def _seed_media_candidates(
    application: FastAPI,
    tmp_path: Path,
) -> dict[str, uuid.UUID]:
    settings = application.state.settings

    rendered_relative = "review-media/current/candidate.mp4"

    rendered_path = settings.resolved_comfyui_output_root / rendered_relative

    rendered_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    rendered_path.write_bytes(b"0123456789-rendered-video")

    canonical_path = settings.resolved_canonical_video_root / "episode_00001" / "clip_00001.mp4"

    canonical_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    canonical_path.write_bytes(b"abcdefghij-canonical-video")

    escaped_path = tmp_path / "outside-video.mp4"

    escaped_path.write_bytes(b"must-not-be-served")

    with application.state.session_factory() as session:
        project = Project(
            name="Review Media",
            slug="review-media",
        )

        episode = Episode(
            project=project,
            episode_number=1,
            title="Media",
            target_runtime_sec=60,
        )

        accepted_clip = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
        )

        canonical_candidate = Candidate(
            clip=accepted_clip,
            candidate_number=1,
            status=CandidateStatus.APPROVED,
            video_path=("review-media/old/candidate.mp4"),
            canonical_video_path=str(canonical_path),
        )

        accepted_clip.canonical_candidate = canonical_candidate

        current_clip = Clip(
            episode=episode,
            clip_index=2,
            status=ClipStatus.REVIEW_PENDING,
            previous_canonical_clip=accepted_clip,
        )

        current_candidate = Candidate(
            clip=current_clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path=rendered_relative,
        )

        escaped_clip = Clip(
            episode=episode,
            clip_index=3,
            status=ClipStatus.REVIEW_PENDING,
            previous_canonical_clip=accepted_clip,
        )

        escaped_candidate = Candidate(
            clip=escaped_clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path="../outside-video.mp4",
        )

        episode.current_clip = current_clip
        episode.last_canonical_clip = accepted_clip

        session.add(project)
        session.commit()

        return {
            "canonical_candidate_id": (canonical_candidate.id),
            "current_candidate_id": (current_candidate.id),
            "escaped_candidate_id": (escaped_candidate.id),
        }


def test_rendered_and_canonical_video_are_served(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_media_candidates(
        application,
        tmp_path,
    )

    with TestClient(application) as client:
        rendered = client.get(
            f"/api/v1/review/candidates/{ids['current_candidate_id']}/video?variant=rendered"
        )

        canonical = client.get(
            f"/api/v1/review/candidates/{ids['canonical_candidate_id']}/video?variant=canonical"
        )

    assert rendered.status_code == 200

    assert rendered.headers["content-type"] == "video/mp4"

    assert rendered.headers["cache-control"] == "no-store"

    assert rendered.headers["x-content-type-options"] == "nosniff"

    assert rendered.content == b"0123456789-rendered-video"

    assert canonical.status_code == 200

    assert canonical.headers["content-type"] == "video/mp4"

    assert canonical.content == b"abcdefghij-canonical-video"


def test_video_endpoint_supports_http_range_requests(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_media_candidates(
        application,
        tmp_path,
    )

    with TestClient(application) as client:
        response = client.get(
            f"/api/v1/review/candidates/{ids['current_candidate_id']}/video?variant=rendered",
            headers={
                "Range": "bytes=0-3",
            },
        )

    assert response.status_code == 206
    assert response.content == b"0123"

    assert response.headers["content-range"] == "bytes 0-3/25"

    assert response.headers["accept-ranges"] == "bytes"


def test_video_endpoint_rejects_missing_and_escaped_paths(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_media_candidates(
        application,
        tmp_path,
    )

    missing_candidate_id = uuid.uuid4()

    with TestClient(application) as client:
        no_canonical = client.get(
            f"/api/v1/review/candidates/{ids['current_candidate_id']}/video?variant=canonical"
        )

        escaped = client.get(
            f"/api/v1/review/candidates/{ids['escaped_candidate_id']}/video?variant=rendered"
        )

        missing_candidate = client.get(
            f"/api/v1/review/candidates/{missing_candidate_id}/video?variant=rendered"
        )

        invalid_variant = client.get(
            f"/api/v1/review/candidates/{ids['current_candidate_id']}/video?variant=latent"
        )

    assert no_canonical.status_code == 404

    assert no_canonical.json() == {"detail": "canonical video does not exist"}

    assert escaped.status_code == 409

    assert escaped.json() == {
        "detail": ("rendered video artifact is outside the configured media root")
    }

    assert missing_candidate.status_code == 404

    assert missing_candidate.json() == {"detail": "candidate does not exist"}

    assert invalid_variant.status_code == 422


def test_missing_video_file_is_not_served(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    settings = application.state.settings

    with application.state.session_factory() as session:
        project = Project(
            name="Missing Media",
            slug="missing-media",
        )

        episode = Episode(
            project=project,
            episode_number=1,
            title="Missing",
            target_runtime_sec=30,
        )

        clip = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
        )

        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path="missing/candidate.mp4",
        )

        session.add(project)
        session.commit()

        candidate_id = candidate.id

    assert not (settings.resolved_comfyui_output_root / "missing/candidate.mp4").exists()

    with TestClient(application) as client:
        response = client.get(f"/api/v1/review/candidates/{candidate_id}/video?variant=rendered")

    assert response.status_code == 404

    assert response.json() == {"detail": "rendered video file is missing"}


def test_rendered_variant_prefers_delivery_artifact_over_raw(
    tmp_path: Path,
) -> None:
    """LF2-R4T-F15-G-P2.2 Part C: the default review-playback variant must
    serve the product-safe delivery artifact when one exists, never the
    raw H3 video that can contain unauthorized speech -- a real defect
    found by tracing this endpoint (previously always served
    candidate.video_path unconditionally)."""
    application = _make_app(tmp_path)
    settings = application.state.settings

    raw_relative = "review-media/silent/candidate.mp4"
    raw_path = settings.resolved_comfyui_output_root / raw_relative
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(b"raw-h3-audio-may-contain-unauthorized-speech")

    delivery_path = settings.resolved_comfyui_output_root / "review-media/silent/delivery/candidate.mp4"
    delivery_path.parent.mkdir(parents=True, exist_ok=True)
    delivery_path.write_bytes(b"product-safe-muted-delivery-audio")

    with application.state.session_factory() as session:
        project = Project(name="Review Media Delivery", slug="review-media-delivery")
        episode = Episode(project=project, episode_number=1, title="Media", target_runtime_sec=60)
        clip = Clip(episode=episode, clip_index=1, status=ClipStatus.REVIEW_PENDING)
        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            video_path=raw_relative,
            artifact_set_json={
                "delivery_video": {
                    "kind": "DELIVERY_VIDEO",
                    "path": str(delivery_path),
                    "sha256": None,
                    "processing_version": "v1",
                    "notes": "deterministic silent delivery",
                },
            },
        )
        session.add(project)
        session.commit()
        candidate_id = candidate.id

    with TestClient(application) as client:
        rendered = client.get(f"/api/v1/review/candidates/{candidate_id}/video?variant=rendered")
        raw = client.get(f"/api/v1/review/candidates/{candidate_id}/video?variant=raw")

    assert rendered.status_code == 200
    assert rendered.content == b"product-safe-muted-delivery-audio", (
        "default review playback must serve the delivery artifact, not raw H3 audio"
    )
    assert raw.status_code == 200
    assert raw.content == b"raw-h3-audio-may-contain-unauthorized-speech", (
        "explicit raw variant must still reach the actual raw H3 artifact for QC/forensic use"
    )


def test_rendered_variant_falls_back_to_raw_when_no_delivery_artifact_exists(
    tmp_path: Path,
) -> None:
    """A speaking Candidate (delivery policy correctly exempts dialogue
    Clips) or any pre-P2.2 render has no delivery_video entry -- rendered
    must still fall back to serving the raw video, not 404."""
    application = _make_app(tmp_path)
    ids = _seed_media_candidates(application, tmp_path)

    with TestClient(application) as client:
        response = client.get(
            f"/api/v1/review/candidates/{ids['current_candidate_id']}/video?variant=rendered"
        )

    assert response.status_code == 200
    assert response.content == b"0123456789-rendered-video"
