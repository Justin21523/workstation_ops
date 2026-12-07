from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Episode, Project
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: FastAPI) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def _make_app(tmp_path: Path) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'autopilot.db'}",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    return application


def _seed_episode(application: FastAPI) -> tuple[str, str]:
    with application.state.session_factory() as session:
        project = Project(name="Autopilot API", slug="autopilot-api")
        episode = Episode(project=project, episode_number=1, title="Episode")
        session.add(project)
        session.commit()
        return str(project.id), str(episode.id)


def test_autopilot_api_blocks_full_production_mode_and_supports_stop(tmp_path: Path) -> None:
    application = _make_app(tmp_path)
    project_id, episode_id = _seed_episode(application)
    client = TestClient(application)

    blocked = client.post(
        f"/api/v1/production/episodes/{episode_id}/autopilot",
        json={
            "enabled": True,
            "mode": "AUTONOMOUS_PRODUCTION",
            "policy_profile": "SAFE_PRODUCTION",
            "project_id": project_id,
        },
    )
    assert blocked.status_code == 409

    enabled = client.post(
        f"/api/v1/production/episodes/{episode_id}/autopilot",
        json={
            "enabled": True,
            "mode": "AUTONOMOUS_ACCEPTANCE",
            "policy_profile": "STRICT_ACCEPTANCE",
            "project_id": project_id,
        },
    )
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True
    assert enabled.json()["auto_confirm_events"] is False

    stopped = client.post(
        f"/api/v1/production/episodes/{episode_id}/autopilot/stop",
        json={"reason": "USER_STOP"},
    )
    assert stopped.status_code == 200
    body = stopped.json()
    assert body["enabled"] is False
    assert body["paused"] is True
    assert body["pause_reason"] == "USER_STOP"
