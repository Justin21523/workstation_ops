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
    ProductionStatus,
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
    database_path = tmp_path / "review-actions.db"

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


def _seed_review_candidate(
    application: FastAPI,
    *,
    suffix: str,
) -> dict[str, object]:
    video_relative = f"review-actions/{suffix}/candidate.mp4"

    latent_relative = f"review-actions/{suffix}/candidate.safetensors"

    output_root = application.state.settings.resolved_comfyui_output_root

    video_source = output_root / video_relative

    latent_source = output_root / latent_relative

    video_source.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    latent_source.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    video_source.write_bytes(f"video-{suffix}".encode())

    latent_source.write_bytes(f"latent-{suffix}".encode())

    with application.state.session_factory() as session:
        project = Project(
            name=f"Review Action {suffix}",
            slug=f"review-action-{suffix}",
        )

        episode = Episode(
            project=project,
            episode_number=1,
            title="Review Action",
            target_runtime_sec=60,
            production_status=(ProductionStatus.REVIEW_PENDING),
        )

        clip = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
            purpose="Review the rendered candidate.",
        )

        candidate = Candidate(
            clip=clip,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            seed=1234,
            video_path=video_relative,
            latent_path=latent_relative,
            qc_review_json={
                "candidate_quality_report": {
                    "components": {
                        "speech_adherence": {
                            "status": "PASS",
                            "classification": "NO_SPEECH",
                        }
                    }
                }
            },
        )

        episode.current_clip = clip

        session.add(project)
        session.commit()

        return {
            "project_id": project.id,
            "episode_id": episode.id,
            "clip_id": clip.id,
            "candidate_id": candidate.id,
            "video_source": video_source,
            "latent_source": latent_source,
        }


def test_approve_candidate_api_promotes_canonical_authority(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_review_candidate(
        application,
        suffix="approve",
    )

    candidate_id = ids["candidate_id"]

    assert isinstance(
        candidate_id,
        uuid.UUID,
    )

    payload = {
        "actual_ending_state": {
            "story_state": {
                "location": "harbor",
                "alberto_position": "left",
                "luca_position": "right",
            }
        },
        "actual_first_speaker": "S2",
        "actual_last_speaker": "S2",
        "checklist": {
            "character_identity_acceptable": True,
            "voice_identity_acceptable": True,
            "speaker_mouth_behavior_acceptable": True,
            "quality_no_critical_failure": True,
            "ending_state_usable": True,
        },
    }

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{candidate_id}/approve",
            json=payload,
        )

    assert response.status_code == 200

    body = response.json()

    assert body["candidate_id"] == str(candidate_id)

    assert body["candidate_status"] == "APPROVED"
    assert body["clip_status"] == "ACCEPTED"

    assert body["canonical_candidate_id"] == str(candidate_id)

    # F8 Section 12: /approve now delegates to ReviewCommandService, which
    # enriches the human-provided ending state with confirmation/evidence
    # provenance (confirmation_mode, evidence hashes, etc). The submitted
    # fields must still be present verbatim.
    for key, value in payload["actual_ending_state"].items():
        assert body["actual_ending_state"][key] == value
    assert body["actual_ending_state"]["confirmation_mode"] == "HUMAN_EDITED"

    assert body["actual_first_speaker"] == "S2"
    assert body["actual_last_speaker"] == "S2"

    assert body["canonical_video_path"] is not None
    assert body["canonical_latent_path"] is not None

    canonical_video = Path(body["canonical_video_path"])

    canonical_latent = Path(body["canonical_latent_path"])

    assert canonical_video.is_file()
    assert canonical_latent.is_file()

    settings = application.state.settings

    assert canonical_video.is_relative_to(settings.resolved_canonical_video_root)

    assert canonical_latent.is_relative_to(settings.resolved_canonical_latent_root)

    with application.state.session_factory() as session:
        candidate = session.get(
            Candidate,
            candidate_id,
        )

        assert candidate is not None

        clip = candidate.clip
        episode = clip.episode

        assert candidate.status is CandidateStatus.APPROVED

        assert clip.status is ClipStatus.ACCEPTED

        assert clip.canonical_candidate_id == candidate.id

        for key, value in payload["actual_ending_state"].items():
            assert clip.actual_ending_state_json[key] == value

        assert episode.last_canonical_clip_id == clip.id


def test_reject_candidate_api_never_creates_canonical_authority(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    ids = _seed_review_candidate(
        application,
        suffix="reject",
    )

    candidate_id = ids["candidate_id"]

    assert isinstance(
        candidate_id,
        uuid.UUID,
    )

    payload = {
        "reason": "  Wrong speaking mouth.  ",
        "review_notes": ("  Keep the prompt but reroll.  "),
    }

    with TestClient(application) as client:
        response = client.post(
            f"/api/v1/review/candidates/{candidate_id}/reject",
            json=payload,
        )

    assert response.status_code == 200

    body = response.json()

    assert body["candidate_status"] == "REJECTED"
    assert body["clip_status"] == "PROMPT_READY"

    assert body["canonical_candidate_id"] is None
    assert body["canonical_video_path"] is None
    assert body["canonical_latent_path"] is None

    assert body["rejection_reason"] == "Wrong speaking mouth."

    assert body["review_notes"] == "Keep the prompt but reroll."

    with application.state.session_factory() as session:
        candidate = session.get(
            Candidate,
            candidate_id,
        )

        assert candidate is not None

        clip = candidate.clip

        assert candidate.status is CandidateStatus.REJECTED

        assert clip.status is ClipStatus.PROMPT_READY

        assert clip.canonical_candidate_id is None

        assert candidate.canonical_video_path is None

        assert candidate.canonical_latent_path is None


def test_review_action_api_validation_and_missing_candidate(
    tmp_path: Path,
) -> None:
    application = _make_app(tmp_path)

    missing_candidate = uuid.uuid4()

    with TestClient(application) as client:
        empty_ending_state = client.post(
            f"/api/v1/review/candidates/{missing_candidate}/approve",
            json={
                "actual_ending_state": {},
                "actual_first_speaker": None,
                "actual_last_speaker": None,
                "checklist": {
                    "character_identity_acceptable": True,
                    "voice_identity_acceptable": True,
                    "speaker_mouth_behavior_acceptable": True,
                    "quality_no_critical_failure": True,
                    "ending_state_usable": True,
                },
            },
        )

        blank_rejection = client.post(
            f"/api/v1/review/candidates/{missing_candidate}/reject",
            json={
                "reason": "   ",
            },
        )

        missing_approval = client.post(
            f"/api/v1/review/candidates/{missing_candidate}/approve",
            json={
                "actual_ending_state": {"story_state": {"verified": True}},
                "checklist": {
                    "character_identity_acceptable": True,
                    "voice_identity_acceptable": True,
                    "speaker_mouth_behavior_acceptable": True,
                    "quality_no_critical_failure": True,
                    "ending_state_usable": True,
                },
            },
        )

        missing_rejection = client.post(
            f"/api/v1/review/candidates/{missing_candidate}/reject",
            json={
                "reason": "Not usable",
            },
        )

    assert empty_ending_state.status_code == 422
    assert blank_rejection.status_code == 422

    assert missing_approval.status_code == 404
    assert missing_approval.json() == {"detail": "candidate does not exist"}

    assert missing_rejection.status_code == 404
    assert missing_rejection.json() == {"detail": "candidate does not exist"}
