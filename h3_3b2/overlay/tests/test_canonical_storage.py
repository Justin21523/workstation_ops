from __future__ import annotations

from pathlib import Path

import pytest

from h3_studio.core.config import AppSettings
from h3_studio.production.canonical_storage import (
    CanonicalStorage,
    CanonicalStorageConflict,
    CanonicalStorageError,
)


def _storage(tmp_path: Path) -> tuple[CanonicalStorage, Path, Path]:
    comfyui_output = tmp_path / "comfyui-output"
    project_root = tmp_path / "project"

    comfyui_output.mkdir()
    project_root.mkdir()

    return (
        CanonicalStorage(
            comfyui_output_root=comfyui_output,
            canonical_video_root=(project_root / "videos" / "canonical"),
            canonical_latent_root=(project_root / "latents" / "canonical"),
        ),
        comfyui_output,
        project_root,
    )


def test_promote_video_copies_and_verifies_without_deleting_source(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, project_root = _storage(tmp_path)

    source = comfyui_output / "projects" / "demo" / "video" / "clip_001" / "candidate_001.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fake-mp4-candidate-content")

    result = storage.promote_video(
        "projects/demo/video/clip_001/candidate_001.mp4",
        clip_index=1,
    )

    expected = (project_root / "videos" / "canonical" / "clip_000001.mp4").resolve()

    assert result.created is True
    assert result.source_path == source.resolve()
    assert result.canonical_path == expected
    assert result.canonical_path.read_bytes() == source.read_bytes()
    assert result.size_bytes == source.stat().st_size
    assert len(result.sha256) == 64

    # Candidate history must remain intact.
    assert source.is_file()


def test_promote_latent_preserves_actual_source_extension(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, project_root = _storage(tmp_path)

    source = comfyui_output / "h3_longform_ref2va" / "clip_00002.safetensors"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"fake-h3-av-latent")

    result = storage.promote_latent(
        "h3_longform_ref2va/clip_00002.safetensors",
        clip_index=2,
    )

    expected = (project_root / "latents" / "canonical" / "clip_000002.safetensors").resolve()

    assert result.created is True
    assert result.canonical_path == expected
    assert result.canonical_path.read_bytes() == b"fake-h3-av-latent"

    # Never assume the old design-document example extension ".pt".
    assert result.canonical_path.suffix == ".safetensors"


def test_same_existing_canonical_content_is_idempotent(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, project_root = _storage(tmp_path)

    source = comfyui_output / "video" / "candidate.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"same-content")

    destination = project_root / "videos" / "canonical" / "clip_000003.mp4"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"same-content")

    result = storage.promote_video(
        "video/candidate.mp4",
        clip_index=3,
    )

    assert result.created is False
    assert result.canonical_path == destination.resolve()
    assert destination.read_bytes() == b"same-content"


def test_different_existing_canonical_content_is_never_overwritten(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, project_root = _storage(tmp_path)

    source = comfyui_output / "video" / "candidate.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"new-candidate")

    destination = project_root / "videos" / "canonical" / "clip_000004.mp4"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"already-canonical")

    with pytest.raises(
        CanonicalStorageConflict,
        match="different content",
    ):
        storage.promote_video(
            "video/candidate.mp4",
            clip_index=4,
        )

    assert destination.read_bytes() == b"already-canonical"


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "../escape.mp4",
        "video/../../escape.mp4",
        "/absolute/escape.mp4",
        r"video\escape.mp4",
    ],
)
def test_unsafe_candidate_artifact_path_is_rejected(
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    storage, _comfyui_output, _project_root = _storage(tmp_path)

    with pytest.raises(CanonicalStorageError):
        storage.promote_video(
            unsafe_path,
            clip_index=1,
        )


def test_symlink_escape_from_comfyui_output_root_is_rejected(
    tmp_path: Path,
) -> None:
    storage, comfyui_output, _project_root = _storage(tmp_path)

    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "candidate.mp4"
    outside_file.write_bytes(b"outside-content")

    link = comfyui_output / "linked.mp4"
    link.symlink_to(outside_file)

    with pytest.raises(
        CanonicalStorageError,
        match="escapes the ComfyUI output root",
    ):
        storage.promote_video(
            "linked.mp4",
            clip_index=1,
        )


@pytest.mark.parametrize("clip_index", [0, -1])
def test_invalid_clip_index_is_rejected(
    tmp_path: Path,
    clip_index: int,
) -> None:
    storage, comfyui_output, _project_root = _storage(tmp_path)

    source = comfyui_output / "candidate.mp4"
    source.write_bytes(b"content")

    with pytest.raises(
        CanonicalStorageError,
        match="clip_index must be at least 1",
    ):
        storage.promote_video(
            "candidate.mp4",
            clip_index=clip_index,
        )


def test_from_settings_uses_configured_resolved_storage_roots(
    tmp_path: Path,
) -> None:
    comfyui_output = tmp_path / "comfyui-output"
    project_root = tmp_path / "project"

    comfyui_output.mkdir()
    project_root.mkdir()

    settings = AppSettings(
        environment="test",
        project_root=project_root,
        comfyui_output_root=comfyui_output,
        canonical_video_root=Path("approved/video"),
        canonical_latent_root=Path("approved/latent"),
    )

    storage = CanonicalStorage.from_settings(settings)

    video_source = comfyui_output / "render" / "candidate.mp4"
    latent_source = comfyui_output / "render" / "candidate.safetensors"

    video_source.parent.mkdir(parents=True)
    video_source.write_bytes(b"video")
    latent_source.write_bytes(b"latent")

    video = storage.promote_video(
        "render/candidate.mp4",
        clip_index=7,
    )
    latent = storage.promote_latent(
        "render/candidate.safetensors",
        clip_index=7,
    )

    assert storage.comfyui_output_root == comfyui_output.resolve()
    assert storage.canonical_video_root == (project_root / "approved" / "video").resolve()
    assert storage.canonical_latent_root == (project_root / "approved" / "latent").resolve()

    assert (
        video.canonical_path == (project_root / "approved" / "video" / "clip_000007.mp4").resolve()
    )

    assert (
        latent.canonical_path
        == (project_root / "approved" / "latent" / "clip_000007.safetensors").resolve()
    )
