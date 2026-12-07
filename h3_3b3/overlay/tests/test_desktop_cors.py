from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.main import create_app


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:5173",
        "http://tauri.localhost",
        "tauri://localhost",
    ],
)
def test_desktop_cors_allows_expected_origins(
    origin: str,
    tmp_path: Path,
) -> None:
    app = create_app(
        AppSettings(
            environment="test",
            project_root=tmp_path,
        )
    )
    client = TestClient(app)

    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_desktop_cors_rejects_arbitrary_origin(
    tmp_path: Path,
) -> None:
    app = create_app(
        AppSettings(
            environment="test",
            project_root=tmp_path,
        )
    )
    client = TestClient(app)

    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://example.invalid",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.headers.get("access-control-allow-origin") is None
