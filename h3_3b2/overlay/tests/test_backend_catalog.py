from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def test_workflow_catalog_lists_configured_h3_templates(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path)
    app = create_app(settings, startup_recovery=_no_recovery)

    with TestClient(app) as client:
        response = client.get("/api/v1/backends/comfyui/workflows")

    assert response.status_code == 200
    body = response.json()
    assert len(body) >= 3
    filenames = {item["filename"] for item in body}
    assert "H3_LONGFORM_REF2VA_01_START_FULLREF_VOICELOCK_16GB.json" in filenames
    assert all(len(item["sha256"]) == 64 for item in body)
