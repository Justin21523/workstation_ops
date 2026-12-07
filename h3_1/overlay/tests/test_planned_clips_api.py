from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Act, Beat, Clip, Episode, Project, Scene
from h3_studio.domain.enums import ProductionStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def test_planned_clip_crud_and_reorder(tmp_path):
    app = create_app(
        AppSettings(
            environment="test",
            project_root=tmp_path,
            database_url=f"sqlite:///{tmp_path / 'clips.db'}",
        ),
        startup_recovery=_no_recovery,
    )
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        project = Project(name="Plan", slug="plan")
        episode = Episode(
            project=project,
            episode_number=1,
            title="Pilot",
            target_runtime_sec=60,
            production_status=ProductionStatus.IDLE,
        )
        act = Act(episode=episode, sequence_number=1, title="Act 1")
        scene = Scene(act=act, sequence_number=1, title="Scene 1")
        beat = Beat(
            scene=scene,
            sequence_number=1,
            title="Beat 1",
            min_clip_budget=1,
            target_clip_budget=2,
            max_clip_budget=2,
        )
        session.add(project)
        session.commit()
        episode_id, beat_id = episode.id, beat.id

    with TestClient(app) as client:
        first = client.post(
            f"/api/v1/planning/episodes/{episode_id}/clips",
            json={"beat_id": str(beat_id), "purpose": "Open scene"},
        )
        assert first.status_code == 201, first.text
        second = client.post(f"/api/v1/planning/beats/{beat_id}/clips")
        assert second.status_code == 201, second.text
        clips = [first.json(), *second.json()]
        assert [clip["clip_index"] for clip in clips] == [1, 2]

        updated = client.patch(
            f"/api/v1/planning/clips/{clips[0]['id']}", json={"purpose": "Revised opening"}
        )
        assert updated.status_code == 200
        duplicate = client.post(f"/api/v1/planning/clips/{clips[0]['id']}/duplicate")
        assert duplicate.status_code == 201
        all_ids = [clips[1]["id"], clips[0]["id"], duplicate.json()["id"]]
        reordered = client.post(
            f"/api/v1/planning/episodes/{episode_id}/clips/reorder", json={"ordered_ids": all_ids}
        )
        assert reordered.status_code == 200, reordered.text
        assert [item["clip_index"] for item in reordered.json()] == [1, 2, 3]

        deleted = client.delete(f"/api/v1/planning/clips/{duplicate.json()['id']}")
        assert deleted.status_code == 200


def test_timeline_marks_planned_clip_stale_after_story_edit(tmp_path):
    app = create_app(
        AppSettings(
            environment="test",
            project_root=tmp_path,
            database_url=f"sqlite:///{tmp_path / 'stale.db'}",
        ),
        startup_recovery=_no_recovery,
    )
    Base.metadata.create_all(app.state.engine)
    with app.state.session_factory() as session:
        project = Project(name="Stale", slug="stale")
        episode = Episode(project=project, episode_number=1, title="Pilot", target_runtime_sec=60)
        act = Act(episode=episode, sequence_number=1, title="Act 1")
        scene = Scene(act=act, sequence_number=1, title="Scene 1")
        beat = Beat(scene=scene, sequence_number=1, title="Beat 1")
        session.add(project)
        session.commit()
        episode_id = episode.id

    with TestClient(app) as client:
        created = client.post(
            f"/api/v1/planning/episodes/{episode_id}/clips",
            json={"beat_id": str(beat.id), "purpose": "Open scene"},
        )
        assert created.status_code == 201
        assert created.json()["planning_snapshot_available"] is True
        with app.state.session_factory() as session:
            persisted = session.get(Clip, uuid.UUID(created.json()["id"]))
            assert persisted is not None
            assert persisted.planning_snapshot_json is not None
        timeline = client.get(f"/api/v1/review/episodes/{episode_id}/timeline")
        assert timeline.status_code == 200
        assert timeline.json()["clips"][0]["planning_state"] == "VALID"

    with app.state.session_factory() as session:
        refreshed_beat = session.get(Beat, beat.id)
        assert refreshed_beat is not None
        refreshed_beat.title = "Rewritten beat"
        refreshed_beat.updated_at = refreshed_beat.updated_at + timedelta(seconds=20)
        session.commit()

    with TestClient(app) as client:
        timeline = client.get(f"/api/v1/review/episodes/{episode_id}/timeline")
        assert timeline.status_code == 200
        assert timeline.json()["clips"][0]["planning_state"] == "STALE"
        assert "inputs changed" in timeline.json()["clips"][0]["planning_state_reason"]
