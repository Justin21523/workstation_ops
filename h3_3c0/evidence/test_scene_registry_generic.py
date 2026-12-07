"""H3-3c0: verify prompt-registry scene_registry supports arbitrary dynamic scene creation, overwrite, query, and cleanup."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings, get_settings
from h3_studio.db.base import Base
from h3_studio.db.models import Project, PromptScene
from h3_studio.db.session import create_database_engine
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def test_scene_registry_dynamic_create_overwrite_query_cleanup(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("H3_STUDIO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("H3_STUDIO_DATABASE_FILENAME", "scene_probe.db")
    get_settings.cache_clear()
    try:
        settings = AppSettings(
            environment="test",
            project_root=tmp_path,
            database_filename="scene_probe.db",
            discord_enabled=False,
            telegram_enabled=False,
            mobile_notifications_enabled=False,
        )
        engine = create_database_engine(settings)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            proj = Project(slug="scene-gen-probe", name="Scene Probe", settings_json={})
            session.add(proj)
            session.commit()
            pid = str(proj.id)

        async def no_rec(_app):
            return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())

        app = create_app(settings, startup_recovery=no_rec)
        dyn_id = "temp_dynamic_observatory_99"
        with TestClient(app) as client:
            r1 = client.put(
                f"/api/v1/projects/{pid}/prompt-registry/scenes/{dyn_id}",
                json={
                    "location": "brass hilltop observatory with a glass dome",
                    "time_of_day": "twilight",
                    "lighting": "cool indigo dusk light",
                    "landmarks": "copper telescope",
                    "ambience": "soft evening hillside wind",
                    "people_policy": "empty",
                    "source_note": "dynamic_probe_v1",
                },
            )
            assert r1.status_code == 200, r1.text
            assert r1.json()["scene_id"] == dyn_id

            # Overwrite dynamic scene fields without touching code
            r2 = client.put(
                f"/api/v1/projects/{pid}/prompt-registry/scenes/{dyn_id}",
                json={
                    "location": "brass hilltop observatory with a glass dome",
                    "time_of_day": "midnight",
                    "lighting": "warm lantern inside and starlight outside",
                    "landmarks": "copper telescope and star charts",
                    "ambience": "distant crickets at night",
                    "people_policy": "cast_only",
                    "source_note": "dynamic_probe_v2",
                },
            )
            assert r2.status_code == 200, r2.text
            assert r2.json()["lighting"] == "warm lantern inside and starlight outside"

            reg = client.get(f"/api/v1/projects/{pid}/prompt-registry")
            assert reg.status_code == 200
            found = [s for s in reg.json()["scenes"] if s["scene_id"] == dyn_id]
            assert len(found) == 1
            assert found[0]["time_of_day"] == "midnight"
            assert found[0]["people_policy"] == "cast_only"

        # Cleanup dynamic test scene and verify clean deletion
        with Session(engine) as session:
            row = session.query(PromptScene).filter_by(scene_id=dyn_id).one()
            session.delete(row)
            session.commit()
            assert session.query(PromptScene).filter_by(scene_id=dyn_id).first() is None
    finally:
        get_settings.cache_clear()
