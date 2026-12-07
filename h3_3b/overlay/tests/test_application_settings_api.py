from fastapi.testclient import TestClient

from h3_studio.db.base import Base
from h3_studio.db.session import create_database_engine
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def test_application_settings_are_typed_and_persist(settings):
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    app = create_app(settings, startup_recovery=no_recovery)
    with TestClient(app) as client:
        initial = client.get("/api/v1/settings")
        assert initial.status_code == 200, initial.text
        assert initial.json()["settings"]["automation_mode"] == "AUTO"

        updated = client.patch(
            "/api/v1/settings",
            json={"automation_mode": "AUTO", "auto_prepare_next": True},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["settings"]["automation_mode"] == "AUTO"
        assert updated.json()["settings"]["auto_prepare_next"] is True

        persisted = client.get("/api/v1/settings")
        assert persisted.json()["settings"]["automation_mode"] == "AUTO"
    engine.dispose()


def test_application_settings_reject_unsupported_values(settings):
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    app = create_app(settings, startup_recovery=no_recovery)
    with TestClient(app) as client:
        response = client.patch("/api/v1/settings", json={"automation_mode": "UNSAFE"})
        assert response.status_code == 422
        assert "MANUAL" in response.json()["detail"]
    engine.dispose()
