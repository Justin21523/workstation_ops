from pathlib import Path

import pytest
from pydantic import ValidationError

from h3_studio.core.config import AppSettings


def test_settings_resolve_project_database(tmp_path: Path) -> None:
    settings = AppSettings(project_root=tmp_path, database_filename="studio.db")

    assert settings.resolved_project_root == tmp_path.resolve()
    assert settings.resolved_database_url == f"sqlite:///{tmp_path.resolve().as_posix()}/studio.db"
    assert settings.api_host == "127.0.0.1"
    assert settings.comfyui_base_url == "http://127.0.0.1:8188"
    assert settings.render_worker_enabled is False


@pytest.mark.parametrize("filename", ["", "../project.db", "nested/project.db"])
def test_database_filename_must_not_escape_project_root(filename: str) -> None:
    with pytest.raises(ValidationError):
        AppSettings(database_filename=filename)
