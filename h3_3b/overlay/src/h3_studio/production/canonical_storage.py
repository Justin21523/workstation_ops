from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal, Self

from h3_studio.core.config import AppSettings, resolve_project_storage_root

if TYPE_CHECKING:
    from h3_studio.db.models import Project

ArtifactKind = Literal["video", "latent"]


class CanonicalStorageError(ValueError):
    """Raised when canonical artifact promotion cannot be completed safely."""


class CanonicalStorageConflict(CanonicalStorageError):
    """Raised when a different canonical artifact already occupies the slot."""


@dataclass(frozen=True, slots=True)
class CanonicalArtifact:
    source_path: Path
    canonical_path: Path
    size_bytes: int
    sha256: str
    created: bool


class CanonicalStorage:
    """
    Promote ComfyUI output artifacts into deterministic project canonical slots.

    Candidate source paths are ComfyUI-output-relative. Canonical destinations
    live below the H3 Studio project root.

    Promotion is copy-based:
        source
        -> temporary file in destination directory
        -> size/SHA-256 verification
        -> atomic os.replace()

    Existing canonical content is never silently replaced with different data.
    """

    def __init__(
        self,
        *,
        comfyui_output_root: Path,
        canonical_video_root: Path,
        canonical_latent_root: Path,
    ) -> None:
        self.comfyui_output_root = comfyui_output_root.expanduser().resolve()
        self.canonical_video_root = canonical_video_root.expanduser().resolve()
        self.canonical_latent_root = canonical_latent_root.expanduser().resolve()

    @classmethod
    def from_settings(cls, settings: AppSettings, project: Project | None = None) -> Self:
        """Build project-scoped canonical storage.

        ``project=None`` is byte-identical to pre-T2-H0B behavior (the
        single shared global root) -- every existing caller that has not
        yet been updated to pass a Project keeps working unchanged. Passing
        the real owning ``Project`` gives structural, non-colliding
        isolation when that Project carries a ``storage_namespace`` (see
        core/config.py); a Project without one still resolves to the
        shared global root, same as ``project=None``.
        """
        project_settings = project.settings_json if project is not None else None
        return cls(
            comfyui_output_root=settings.resolved_comfyui_output_root,
            canonical_video_root=resolve_project_storage_root(
                settings, project_settings,
                key="canonical_video_root", default=settings.resolved_canonical_video_root,
            ),
            canonical_latent_root=resolve_project_storage_root(
                settings, project_settings,
                key="canonical_latent_root", default=settings.resolved_canonical_latent_root,
            ),
        )

    def promote_video(
        self,
        artifact_relative_path: str,
        *,
        clip_index: int,
        episode_id: uuid.UUID | None = None,
    ) -> CanonicalArtifact:
        return self._promote(
            artifact_relative_path,
            clip_index=clip_index,
            episode_id=episode_id,
            kind="video",
        )

    def promote_latent(
        self,
        artifact_relative_path: str,
        *,
        clip_index: int,
        episode_id: uuid.UUID | None = None,
    ) -> CanonicalArtifact:
        return self._promote(
            artifact_relative_path,
            clip_index=clip_index,
            episode_id=episode_id,
            kind="latent",
        )

    def _promote(
        self,
        artifact_relative_path: str,
        *,
        clip_index: int,
        kind: ArtifactKind,
        episode_id: uuid.UUID | None = None,
    ) -> CanonicalArtifact:
        if clip_index < 1:
            raise CanonicalStorageError("clip_index must be at least 1")

        source = self._resolve_source(artifact_relative_path)
        source_size = source.stat().st_size
        source_sha256 = _sha256_file(source)

        destination = self._canonical_destination(
            source,
            clip_index=clip_index,
            episode_id=episode_id,
            kind=kind,
        )

        if destination.exists():
            if not destination.is_file():
                raise CanonicalStorageConflict(
                    f"canonical destination is not a file: {destination}"
                )

            existing_size = destination.stat().st_size
            existing_sha256 = _sha256_file(destination)

            if existing_size == source_size and existing_sha256 == source_sha256:
                return CanonicalArtifact(
                    source_path=source,
                    canonical_path=destination,
                    size_bytes=existing_size,
                    sha256=existing_sha256,
                    created=False,
                )

            raise CanonicalStorageConflict(
                f"canonical destination already contains different content: {destination}"
            )

        destination.parent.mkdir(parents=True, exist_ok=True)

        temp_fd, temp_name = tempfile.mkstemp(
            prefix=f".{destination.name}.tmp-",
            dir=destination.parent,
        )
        temp_path = Path(temp_name)

        try:
            with os.fdopen(temp_fd, "wb") as temp_file:
                with source.open("rb") as source_file:
                    shutil.copyfileobj(
                        source_file,
                        temp_file,
                        length=1024 * 1024,
                    )
                temp_file.flush()
                os.fsync(temp_file.fileno())

            copied_size = temp_path.stat().st_size
            copied_sha256 = _sha256_file(temp_path)

            if copied_size != source_size:
                raise CanonicalStorageError("canonical copy verification failed: size mismatch")

            if copied_sha256 != source_sha256:
                raise CanonicalStorageError("canonical copy verification failed: SHA-256 mismatch")

            os.replace(temp_path, destination)
            _fsync_directory(destination.parent)

        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

        return CanonicalArtifact(
            source_path=source,
            canonical_path=destination,
            size_bytes=source_size,
            sha256=source_sha256,
            created=True,
        )

    def resolve_candidate_artifact(
        self,
        artifact_relative_path: str,
    ) -> Path:
        """Resolve and validate one ComfyUI-output-relative Candidate file."""
        return self._resolve_source(artifact_relative_path)

    def verify_canonical_artifact(
        self,
        artifact: CanonicalArtifact,
        *,
        kind: ArtifactKind,
    ) -> None:
        """Verify that a promoted canonical file still matches its receipt."""

        path = artifact.canonical_path.expanduser().resolve()

        expected_root = {
            "video": self.canonical_video_root,
            "latent": self.canonical_latent_root,
        }[kind]

        if not path.is_relative_to(expected_root):
            raise CanonicalStorageError(f"{kind} canonical artifact is outside its configured root")

        if path.is_symlink() or not path.is_file():
            raise CanonicalStorageError(
                f"{kind} canonical artifact is missing or not a regular file: {path}"
            )

        current_size = path.stat().st_size
        current_sha256 = _sha256_file(path)

        if current_size != artifact.size_bytes or current_sha256 != artifact.sha256:
            raise CanonicalStorageError(f"{kind} canonical artifact verification failed: {path}")

    def discard_created_artifact(
        self,
        artifact: CanonicalArtifact,
    ) -> None:
        """
        Remove an artifact created by the current promotion attempt.

        Idempotently reused canonical files are never removed. Before unlinking,
        verify that the destination still contains exactly the bytes this
        promotion created so cleanup can never delete unrelated content.
        """

        if not artifact.created:
            return

        path = artifact.canonical_path

        allowed_roots = (
            self.canonical_video_root,
            self.canonical_latent_root,
        )
        if not any(path.is_relative_to(root) for root in allowed_roots):
            raise CanonicalStorageError("refusing to discard artifact outside canonical roots")

        if not path.exists():
            return

        if path.is_symlink() or not path.is_file():
            raise CanonicalStorageConflict(
                f"canonical cleanup target is not a regular file: {path}"
            )

        current_size = path.stat().st_size
        current_sha256 = _sha256_file(path)

        if current_size != artifact.size_bytes or current_sha256 != artifact.sha256:
            raise CanonicalStorageConflict(
                f"canonical cleanup target changed after promotion; refusing to remove it: {path}"
            )

        path.unlink()
        _fsync_directory(path.parent)

    def _resolve_source(self, artifact_relative_path: str) -> Path:
        if not artifact_relative_path:
            raise CanonicalStorageError("candidate artifact path must not be empty")

        if "\\" in artifact_relative_path:
            raise CanonicalStorageError("candidate artifact path must use POSIX separators")

        relative = PurePosixPath(artifact_relative_path)

        if relative.is_absolute() or ".." in relative.parts:
            raise CanonicalStorageError(
                "candidate artifact path must be safely relative to the ComfyUI output root"
            )

        source = (self.comfyui_output_root / Path(*relative.parts)).resolve()

        if not source.is_relative_to(self.comfyui_output_root):
            raise CanonicalStorageError("candidate artifact escapes the ComfyUI output root")

        if not source.is_file():
            raise CanonicalStorageError(
                f"candidate artifact does not exist: {artifact_relative_path}"
            )

        return source

    def _canonical_destination(
        self,
        source: Path,
        *,
        clip_index: int,
        kind: ArtifactKind,
        episode_id: uuid.UUID | None = None,
    ) -> Path:
        directory: Path = {
            "video": self.canonical_video_root,
            "latent": self.canonical_latent_root,
        }[kind]

        # H0D: clip_index is unique only within one Episode
        # (clip_index_per_episode), so two different Episodes of the same
        # Project (e.g. T2-A's sibling qualification Episodes) can both
        # promote a Clip at the same clip_index. Nesting under the Episode's
        # stable identity when known prevents that collision. episode_id is
        # optional so existing legacy canonical paths (promoted before this
        # fix, or any caller not yet passing it) keep resolving unchanged.
        if episode_id is not None:
            directory = directory / f"ep_{episode_id.hex}"

        return (directory / f"clip_{clip_index:06d}{source.suffix}").resolve()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as file_handle:
        while chunk := file_handle.read(1024 * 1024):
            digest.update(chunk)

    return digest.hexdigest()


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
