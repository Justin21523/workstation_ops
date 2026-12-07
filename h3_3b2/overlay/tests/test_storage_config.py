from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from h3_studio.core.config import AppSettings


def test_default_project_storage_roots_resolve_under_project_root(
    tmp_path: Path,
) -> None:
    comfyui_output = tmp_path / "comfy-output"

    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "project",
        comfyui_output_root=comfyui_output,
    )

    project_root = (tmp_path / "project").resolve()

    assert settings.resolved_comfyui_output_root == comfyui_output.resolve()
    assert settings.resolved_candidate_video_root == (project_root / "videos" / "candidates")
    assert settings.resolved_canonical_video_root == (project_root / "videos" / "canonical")
    assert settings.resolved_candidate_latent_root == (project_root / "latents" / "candidates")
    assert settings.resolved_canonical_latent_root == (project_root / "latents" / "canonical")


def test_absolute_project_storage_override_is_preserved(
    tmp_path: Path,
) -> None:
    external_video = tmp_path / "external" / "canonical-video"
    external_latent = tmp_path / "external" / "canonical-latent"

    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "project",
        canonical_video_root=external_video,
        canonical_latent_root=external_latent,
    )

    assert settings.resolved_canonical_video_root == external_video.resolve()
    assert settings.resolved_canonical_latent_root == external_latent.resolve()


@pytest.mark.parametrize(
    "field_name",
    [
        "candidate_video_root",
        "canonical_video_root",
        "candidate_latent_root",
        "canonical_latent_root",
    ],
)
def test_relative_project_storage_root_cannot_escape_project_root(
    tmp_path: Path,
    field_name: str,
) -> None:
    with pytest.raises(
        ValidationError,
        match="must not escape project_root",
    ):
        AppSettings(
            environment="test",
            project_root=tmp_path,
            **{field_name: Path("../outside")},
        )


@pytest.mark.parametrize(
    "field_name",
    [
        "candidate_video_root",
        "canonical_video_root",
        "candidate_latent_root",
        "canonical_latent_root",
    ],
)
def test_empty_project_storage_root_is_rejected(
    tmp_path: Path,
    field_name: str,
) -> None:
    with pytest.raises(
        ValidationError,
        match="must not be empty",
    ):
        AppSettings(
            environment="test",
            project_root=tmp_path,
            **{field_name: Path(".")},
        )
