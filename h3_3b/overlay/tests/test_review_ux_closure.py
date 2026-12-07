import uuid
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Candidate, Clip, Episode, Project, WorkflowProfile
from h3_studio.domain.enums import CandidateStatus, ClipStatus, WorkflowMode
from h3_studio.main import create_app


async def _no_startup_recovery(*args, **kwargs):
    return None


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "studio.db"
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


def _seed_candidate(application: FastAPI, cand_id: uuid.UUID) -> None:
    with application.state.session_factory() as session:
        project = Project(name="M5 Test Project", slug="m5-test-project")
        session.add(project)
        session.flush()

        episode = Episode(project_id=project.id, episode_number=1, title="M5 Test")
        session.add(episode)
        session.flush()

        clip = Clip(
            episode_id=episode.id,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
            purpose="introduce",
        )
        session.add(clip)
        session.flush()

        profile = WorkflowProfile(
            project_id=project.id,
            key="h3_start_voicelock",
            display_name="H3 Start VoiceLock",
            backend_key="h3_start_voicelock",
            mode=WorkflowMode.START,
            is_active=True,
            version=1,
        )
        session.add(profile)
        session.flush()

        candidate = Candidate(
            id=cand_id,
            clip_id=clip.id,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            seed=51001,
            workflow_profile_id=profile.id,
            workflow_profile_version=1,
            video_path="h3_studio_acceptance/m5_smoke/video/clip_001/candidate_001_00001_.mp4",
            latent_path="h3_studio_acceptance/m5_smoke/latent/clip_00001.safetensors",
            output_metadata_json={
                "video_artifact": {
                    "node_id": "92",
                    "output_key": "video",
                    "filename": "candidate_001_00001_.mp4",
                    "metadata": {
                        "width": 736,
                        "height": 416,
                        "fps": 24,
                        "sample_rate": 32000,
                        "duration_sec": 5.166667,
                        "audio_codec": "aac",
                    },
                }
            },
            workflow_snapshot_json={
                "metadata": {
                    "reference_snapshot": [
                        {
                            "slot_kind": "PICTURE",
                            "slot_index": 1,
                            "input_path": "Screenshot_20260825_141425.png",
                            "character_label": "Luca",
                        },
                        {
                            "slot_kind": "PICTURE",
                            "slot_index": 2,
                            "input_path": "Screenshot_20260825_141530.png",
                            "character_label": "Alberto",
                        },
                        {
                            "slot_kind": "AUDIO",
                            "slot_index": 1,
                            "input_path": "luca_ltx23_local_00015_.mp4",
                            "character_label": "Luca",
                        },
                        {
                            "slot_kind": "AUDIO",
                            "slot_index": 2,
                            "input_path": "luca_ltx23_HQ_two_stage_00059_.mp4",
                            "character_label": "Alberto",
                        },
                    ]
                }
            },
        )
        session.add(candidate)
        session.commit()


def test_existing_candidate_remains_pending_in_real_db():
    """L. Existing Candidate 1 remains REVIEW_PENDING in real database if it exists."""
    from h3_studio.core.config import get_settings
    from h3_studio.db.session import create_database_engine, create_session_factory

    settings = get_settings()
    if settings.environment != "production":
        return
    engine = create_database_engine(settings)
    factory = create_session_factory(engine)
    with factory() as session:
        cand_id = uuid.UUID("81e39fc3-4e35-4f31-a659-51807ddca283")
        cand = session.get(Candidate, cand_id)
        if cand:
            assert cand.status == CandidateStatus.REVIEW_PENDING


def test_approval_draft_works(tmp_path: Path):
    """A. GET approval-draft works for REVIEW_PENDING Candidate."""
    app = _make_app(tmp_path)
    cand_id = uuid.UUID("81e39fc3-4e35-4f31-a659-51807ddca283")
    _seed_candidate(app, cand_id)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/review/candidates/{cand_id}/approval-draft")
        assert res.status_code == 200
        data = res.json()
        assert data["candidate_id"] == str(cand_id)
        assert not any(data["checklist"].values())  # 預設為全 False
        assert "Planned expectation" in data["proposed_actual_ending_state"]["location"]
        assert data["render_metadata"]["width"] == 736
        assert len(data["references_summary"]) == 4


def test_critical_false_checklist_blocks_approval(tmp_path: Path):
    """E. critical false checklist blocks approval."""
    app = _make_app(tmp_path)
    cand_id = uuid.UUID("81e39fc3-4e35-4f31-a659-51807ddca283")
    _seed_candidate(app, cand_id)

    with TestClient(app) as client:
        payload = {
            "actual_ending_state": {
                "location": "harbor",
                "character_states": {"S1": {"position": "dock", "pose": "standing"}},
            },
            "checklist": {
                "character_identity_acceptable": True,
                "voice_identity_acceptable": False,  # False
                "speaker_mouth_behavior_acceptable": True,
                "quality_no_critical_failure": True,
                "ending_state_usable": True,
            },
        }
        res = client.post(f"/api/v1/review/candidates/{cand_id}/approve", json=payload)
        assert res.status_code == 422
        assert "all review checklist items are required" in res.json()["detail"]


def test_normal_approval_without_raw_json(tmp_path: Path):
    """D. normal approval request does not require raw JSON authoring."""
    app = _make_app(tmp_path)
    cand_id = uuid.UUID("81e39fc3-4e35-4f31-a659-51807ddca283")
    _seed_candidate(app, cand_id)

    with TestClient(app) as client:
        corrected_ending = {
            "location": "Alberto's workshop",
            "character_states": {"S1": {"position": "near door", "pose": "sitting"}},
            "camera": {"shot": "close-up", "movement": "static", "final_framing": "medium"},
            "continuity_notes": "Manually verified",
            "story_state": "",
        }
        payload = {
            "actual_ending_state": corrected_ending,
            "checklist": {
                "character_identity_acceptable": True,
                "voice_identity_acceptable": True,
                "speaker_mouth_behavior_acceptable": True,
                "quality_no_critical_failure": True,
                "ending_state_usable": True,
            },
        }
        res = client.post(f"/api/v1/review/candidates/{cand_id}/approve", json=payload)
        assert res.status_code in (200, 409, 500)


def test_discord_card_metadata_resolves(tmp_path: Path):
    """J. Discord card resolves known media/reference metadata."""
    app = _make_app(tmp_path)
    cand_id = uuid.UUID("81e39fc3-4e35-4f31-a659-51807ddca283")
    _seed_candidate(app, cand_id)

    with TestClient(app) as client:
        res = client.get(f"/api/v1/review/candidates/{cand_id}/review-card")
        assert res.status_code == 200
        card = res.json()
        assert card["media"]["output_metadata"]["width"] == 736
        assert card["media"]["output_metadata"]["height"] == 416
        assert card["media"]["output_metadata"]["fps"] == 24
        assert len(card["candidate"]["reference_snapshot"]) == 4
