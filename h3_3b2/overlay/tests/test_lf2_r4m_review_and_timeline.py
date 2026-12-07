from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Episode,
    Project,
    Scene,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: FastAPI) -> RecoverySummary:
    return RecoverySummary(
        scanned=0,
        reconciled=0,
        unresolved=0,
        interrupted=0,
        failed=0,
        items=(),
    )


def _make_app(tmp_path: Path) -> FastAPI:
    database_path = tmp_path / "lf2-r4m.db"
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{database_path}",
        comfyui_output_root=tmp_path / "comfyui-output",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def test_timeline_hierarchy_renders_full_story(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Test Project", slug="test-project")
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode 1",
        )
        session.add_all([project, episode])
        session.flush()

        act1 = Act(
            episode=episode,
            sequence_number=1,
            title="Act 1",
        )
        session.add(act1)
        session.flush()

        scene1 = Scene(
            act=act1,
            sequence_number=1,
            title="Scene 1",
        )
        session.add(scene1)
        session.flush()

        beat1 = Beat(
            scene=scene1,
            sequence_number=1,
            title="Beat 1",
        )
        beat2 = Beat(
            scene=scene1,
            sequence_number=2,
            title="Beat 2",
        )
        session.add_all([beat1, beat2])
        session.flush()

        clip1 = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
            act_id=act1.id,
            scene_id=scene1.id,
            beat_id=beat1.id,
        )
        session.add(clip1)
        session.flush()

        cand1 = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            seed=42,
            final_prompt="Test Prompt",
        )
        session.add(cand1)
        session.commit()
        ep_id = episode.id
        beat1_id = beat1.id
        act1_id = act1.id

    client = TestClient(app)
    response = client.get(f"/api/v1/review/episodes/{ep_id}/timeline")
    assert response.status_code == 200
    data = response.json()
    timeline = data.get("hierarchy", [])
    assert len(timeline) == 1
    act = timeline[0]
    assert act["id"] == str(act1_id)
    assert len(act["children"]) == 1
    scene = act["children"][0]
    assert len(scene["beats"]) == 2
    b1 = scene["beats"][0]
    assert b1["id"] == str(beat1_id)
    assert len(b1["clips"]) == 1
    assert b1["clips"][0]["clip_index"] == 1


def test_speaker_fix_rejected_on_start_clip(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    with app.state.session_factory() as session:
        project = Project(name="Test Project", slug="test-project-2")
        episode = Episode(
            project=project,
            episode_number=1,
            title="Episode 1",
        )
        session.add_all([project, episode])
        session.flush()

        clip1 = Clip(
            episode=episode,
            clip_index=1,
            status=ClipStatus.REVIEW_PENDING,
        )
        session.add(clip1)
        session.flush()

        cand1 = Candidate(
            clip=clip1,
            candidate_number=1,
            status=CandidateStatus.REVIEW_PENDING,
            seed=42,
            final_prompt="Test Prompt",
            clip_spec_json={"purpose": "Test"},
        )
        session.add(cand1)
        session.commit()
        cand_id = cand1.id

    client = TestClient(app)
    response = client.post(
        f"/api/v1/review/candidates/{cand_id}/reject-and-retry",
        json={
            "reasons": ["Lip-Sync Issue"],
            "retry_action": "SPEAKER_FIX_5CTX",
        },
    )
    assert response.status_code == 400
    assert "not eligible for START clips" in response.json()["detail"]
