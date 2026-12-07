from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from h3_studio.core.config import AppSettings, get_settings
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary
from h3_studio.versioning import API_CONTRACT_VERSION, BACKEND_BUILD, product_version


def _alembic_config() -> Config:
    backend_root = Path(__file__).resolve().parents[1]
    return Config(backend_root / "alembic.ini")


def test_migration_round_trip_and_health(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    database_path = tmp_path / "project.db"
    monkeypatch.setenv("H3_STUDIO_DATABASE_URL", f"sqlite:///{database_path}")
    monkeypatch.setenv("H3_STUDIO_ENVIRONMENT", "test")
    get_settings.cache_clear()
    config = _alembic_config()

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")

    settings = AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{database_path}",
    )

    async def no_startup_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0,
            reconciled=0,
            unresolved=0,
            interrupted=0,
            failed=0,
            items=(),
        )

    with TestClient(
        create_app(
            settings,
            startup_recovery=no_startup_recovery,
        )
    ) as client:
        response = client.get("/api/v1/health")
        build_response = client.get("/api/v1/build-info")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["database"]["reachable"] is True
    assert payload["database"]["schema_revision"] == "g6h7i8j9k0l1"
    assert build_response.status_code == 200
    build = build_response.json()
    assert build["product_version"] == product_version()
    assert build["backend_build"] == BACKEND_BUILD
    assert build["api_contract_version"] == API_CONTRACT_VERSION
    assert build["database_revision"] == "g6h7i8j9k0l1"
    get_settings.cache_clear()


def test_product_version_sources_match() -> None:
    root = Path(__file__).resolve().parents[2]
    expected = (root / "VERSION").read_text(encoding="utf-8").strip()
    assert product_version() == expected
    tauri_config = (root / "frontend/src-tauri/tauri.conf.json").read_text(encoding="utf-8")
    cargo_config = (root / "frontend/src-tauri/Cargo.toml").read_text(encoding="utf-8")
    assert f'"version": "{expected}"' in tauri_config
    assert f'version = "{expected}"' in cargo_config
