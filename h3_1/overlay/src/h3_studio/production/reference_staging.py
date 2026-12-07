"""Explicit, checksum-preserving staging of Candidate references for ComfyUI."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Reference
from h3_studio.domain.enums import ReferenceMediaType, ReferenceSlotKind
from h3_studio.workflows.injector import ReferenceInjection


class ReferenceStagingError(ValueError):
    """Raised when managed reference staging cannot be proven safe."""


@dataclass(frozen=True, slots=True)
class StagedReferenceSet:
    references: tuple[ReferenceInjection, ...]
    records: tuple[dict[str, Any], ...]

    @property
    def ready(self) -> bool:
        return bool(self.references) and all(item.get("verified") for item in self.records)


def _safe_relative(value: object) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise ReferenceStagingError("reference snapshot is missing input_path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ReferenceStagingError("reference snapshot contains an unsafe relative path")
    return path


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_filename(value: str) -> str:
    name = Path(value).name
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name or "reference.bin"


def _media_type_for_slot(slot_kind: ReferenceSlotKind) -> ReferenceMediaType:
    return {
        ReferenceSlotKind.PICTURE: ReferenceMediaType.IMAGE,
        ReferenceSlotKind.AUDIO: ReferenceMediaType.AUDIO,
        ReferenceSlotKind.VIDEO: ReferenceMediaType.VIDEO,
        ReferenceSlotKind.VIDEO_AUDIO: ReferenceMediaType.VIDEO_AUDIO,
    }[slot_kind]


def _stage_one(
    *,
    reference_id: str | None,
    reference_version: int | None,
    checksum: str | None,
    media_type: str | None,
    slot_kind: ReferenceSlotKind,
    slot_index: int,
    source_input_path: str,
    project_root: Path,
    input_root: Path,
) -> tuple[str, dict[str, Any]]:
    if not reference_id:
        raise ReferenceStagingError("reference snapshot is missing reference_id")
    if reference_version is None or not checksum:
        raise ReferenceStagingError(
            f"reference {reference_id} is missing immutable version/checksum metadata"
        )
    if media_type != _media_type_for_slot(slot_kind).value:
        raise ReferenceStagingError(
            f"reference {reference_id} media type does not match {slot_kind.value}"
        )
    relative = _safe_relative(source_input_path)
    project_root = project_root.resolve()
    input_root = input_root.resolve()
    source = (project_root / Path(*relative.parts)).resolve()
    if project_root not in source.parents:
        raise ReferenceStagingError("reference source escapes the configured project root")
    if not source.is_file():
        raise ReferenceStagingError(f"managed reference source is unavailable: {relative}")
    source_digest = _digest(source)
    if source_digest != checksum:
        raise ReferenceStagingError(f"reference checksum mismatch: {relative}")

    # ComfyUI's LoadImage combo exposes files in the input root, but not
    # nested directories on the installed runtime.  Keep an application-owned
    # namespace in the filename so the transport remains isolated and visible.
    namespace = input_root
    filename = (
        f"h3_studio_{reference_id}_v{reference_version}_{checksum[:16]}_"
        f"{_safe_filename(relative.name)}"
    )
    destination = namespace / filename
    if input_root not in destination.parents:
        raise ReferenceStagingError("staged reference path escapes the ComfyUI input root")
    namespace.mkdir(parents=True, exist_ok=True)
    reused = destination.is_file()
    if reused and _digest(destination) != source_digest:
        raise ReferenceStagingError("staged reference checksum conflict; refusing overwrite")
    if not reused:
        with NamedTemporaryFile(dir=namespace, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            shutil.copyfile(source, temp_path)
            os.replace(temp_path, destination)
        finally:
            temp_path.unlink(missing_ok=True)
    destination_digest = _digest(destination)
    if destination_digest != source_digest:
        raise ReferenceStagingError("staged reference checksum verification failed")
    staged_path = destination.relative_to(input_root).as_posix()
    return staged_path, {
        "reference_id": reference_id,
        "reference_version_id": reference_id,
        "reference_version": reference_version,
        "slot_kind": slot_kind.value,
        "slot_index": slot_index,
        "media_type": media_type,
        "source_input_path": relative.as_posix(),
        "staged_input_path": staged_path,
        "checksum": checksum,
        "source_exists": True,
        "destination_exists": True,
        "destination_checksum": destination_digest,
        "verified": True,
        "reused": reused,
    }


def stage_raw_video_for_continuation_context(
    video_path: Path, *, input_root: Path
) -> Path:
    """Stage an approved raw video file into ComfyUI's flat input root.

    ComfyUI's native ``LoadVideo`` node exposes a COMBO of filenames already
    present in its input directory -- it does not accept an arbitrary
    filesystem path. SILENT_VIDEO_ONLY_CONTEXT continuation loads previous-
    clip video frames through that node (rather than the combined AV
    latent), so the source file must be staged here first. Returns the
    staged file's absolute path inside ``input_root``.
    """
    input_root = input_root.resolve()
    video_path = video_path.resolve()
    if not video_path.is_file():
        raise ReferenceStagingError(
            f"continuation context video is unavailable: {video_path}"
        )
    source_digest = _digest(video_path)
    filename = f"h3_studio_context_{source_digest[:16]}_{_safe_filename(video_path.name)}"
    destination = input_root / filename
    if input_root not in destination.parents:
        raise ReferenceStagingError(
            "staged continuation video path escapes the ComfyUI input root"
        )
    input_root.mkdir(parents=True, exist_ok=True)
    reused = destination.is_file()
    if reused and _digest(destination) != source_digest:
        raise ReferenceStagingError(
            "staged continuation video checksum conflict; refusing overwrite"
        )
    if not reused:
        with NamedTemporaryFile(dir=input_root, delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            shutil.copyfile(video_path, temp_path)
            os.replace(temp_path, destination)
        finally:
            temp_path.unlink(missing_ok=True)
    if _digest(destination) != source_digest:
        raise ReferenceStagingError("staged continuation video checksum verification failed")
    return destination


def stage_reference_injections(
    session: Session,
    references: tuple[ReferenceInjection, ...],
    *,
    project_root: Path,
    input_root: Path,
) -> StagedReferenceSet:
    """Stage the exact semantic references selected for one runtime prompt."""
    staged: list[ReferenceInjection] = []
    records: list[dict[str, Any]] = []
    for item in references:
        if item.reference_id is None:
            raise ReferenceStagingError("production reference injection has no authority id")
        reference = session.get(Reference, uuid.UUID(item.reference_id))
        if reference is None or reference.project_id is None:
            raise ReferenceStagingError(f"reference does not exist: {item.reference_id}")
        if not reference.is_active or not reference.is_locked:
            raise ReferenceStagingError(f"reference is not active and locked: {reference.key}")
        source_path = reference.managed_path or reference.source_uri
        staged_path, record = _stage_one(
            reference_id=str(reference.id),
            reference_version=reference.version,
            checksum=reference.checksum or item.checksum,
            media_type=reference.media_type.value,
            slot_kind=item.slot_kind,
            slot_index=item.slot_index,
            source_input_path=source_path,
            project_root=project_root,
            input_root=input_root,
        )
        staged.append(item.model_copy(update={"input_path": staged_path}))
        records.append(record)
    return StagedReferenceSet(tuple(staged), tuple(records))


def stage_candidate_references(
    candidate: Candidate,
    *,
    project_root: Path,
    input_root: Path,
) -> dict[str, Any]:
    metadata = candidate.workflow_snapshot_json.get("metadata", {})
    references = metadata.get("reference_snapshot", []) if isinstance(metadata, dict) else []
    if not isinstance(references, list):
        raise ReferenceStagingError("candidate reference snapshot is invalid")
    project_root = project_root.resolve()
    input_root = input_root.resolve()
    staged: list[dict[str, Any]] = []
    input_root.mkdir(parents=True, exist_ok=True)
    for item in references:
        if not isinstance(item, dict):
            raise ReferenceStagingError("candidate reference snapshot contains an invalid entry")
        source_path = (
            item.get("source_input_path") or item.get("managed_path") or item.get("input_path")
        )
        kind = ReferenceSlotKind(str(item.get("slot_kind")))
        staged_path, record = _stage_one(
            reference_id=item.get("reference_id"),
            reference_version=item.get("reference_version"),
            checksum=item.get("checksum"),
            media_type=item.get("media_type"),
            slot_kind=kind,
            slot_index=int(item.get("slot_index") or 1),
            source_input_path=str(source_path or ""),
            project_root=project_root,
            input_root=input_root,
        )
        staged.append({**record, "input_path": staged_path, "staged": True})
    return {
        "required": len(references),
        "staged": len(staged),
        "ready": len(staged) == len(references),
        "references": staged,
        "mutation_performed": bool(staged),
    }
