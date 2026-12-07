from __future__ import annotations

import hashlib
import mimetypes
import shutil
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from h3_studio.core.config import AppSettings
from h3_studio.db.models import Candidate, Project, Reference, ReferenceBinding, WorkflowProfile
from h3_studio.domain.enums import ReferenceMediaType, ReferenceSlotKind
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

router = APIRouter(prefix="/projects/{project_id}/references", tags=["references"])


class ReferenceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str = Field(min_length=1, max_length=160)
    media_type: ReferenceMediaType
    source_uri: str = Field(min_length=1)
    notes: str | None = None


class BindingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    workflow_profile_id: uuid.UUID
    subject_key: str | None = None
    speaker_key: str | None = None
    entity_label: str | None = None
    slot_kind: ReferenceSlotKind
    slot_index: int = Field(ge=1)


class ReferenceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tags: list[str] = Field(default_factory=list)
    notes: str | None = None
    subject_key: str | None = None
    speaker_key: str | None = None
    entity_label: str | None = None
    key: str | None = Field(default=None, min_length=1, max_length=160)


def _managed_copy(
    settings: AppSettings, project: Project, source: str, key: str, version: int
) -> tuple[str, str]:
    source_path = Path(source).expanduser().resolve()
    if not source_path.is_file():
        raise ValueError("source_uri must point to an existing local file")
    project_root = settings.resolved_project_root
    destination_dir = project_root / "references" / str(project.id)
    destination_dir.mkdir(parents=True, exist_ok=True)
    # Every version gets an immutable path.  This is deliberate: a locked or
    # already-bound reference must never be replaced in-place by a later upload.
    destination = destination_dir / f"{key}.v{version}{source_path.suffix.lower()}"
    shutil.copy2(source_path, destination)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    return destination.relative_to(project_root).as_posix(), digest


@router.get("")
def list_references(project_id: uuid.UUID, request: Request) -> list[dict[str, object]]:
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        project_root = request.app.state.settings.resolved_project_root
        candidates = [
            candidate
            for candidate in session.scalars(select(Candidate)).all()
            if candidate.clip.episode.project_id == project_id
        ]
        usage: dict[uuid.UUID, int] = {}
        for candidate in candidates:
            snapshot = candidate.workflow_snapshot_json or {}
            metadata = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
            refs = metadata.get("reference_snapshot", []) if isinstance(metadata, dict) else []
            for item in refs if isinstance(refs, list) else []:
                if isinstance(item, dict):
                    raw_id = item.get("reference_id")
                    try:
                        if raw_id:
                            ref_id = uuid.UUID(str(raw_id))
                            usage[ref_id] = usage.get(ref_id, 0) + 1
                    except ValueError:
                        continue
        return [
            {
                "id": item.id,
                "key": item.key,
                "media_type": item.media_type.value,
                "version": item.version,
                "managed_path": item.managed_path,
                "absolute_path": (project_root / item.managed_path).resolve().as_posix()
                if item.managed_path
                else None,
                "checksum": item.checksum,
                "is_locked": item.is_locked,
                "is_active": item.is_active,
                "source_uri": item.source_uri,
                "tags": list(item.tags_json or []),
                "notes": item.notes,
                "preview_url": f"/api/v1/projects/{project_id}/references/{item.id}/media",
                "used_by_candidates": usage.get(item.id, 0),
                "production_ready": bool(item.is_active and item.is_locked),
                "bindings": [
                    {
                        "subject_key": b.subject_key,
                        "speaker_key": b.speaker_key,
                        "entity_label": b.entity_label,
                        "slot_kind": b.slot_kind.value if b.slot_kind else None,
                        "slot_index": b.slot_index,
                        "workflow_profile_id": b.workflow_profile_id,
                    }
                    for b in item.bindings
                    if b.is_active
                ],
            }
            for item in sorted(project.references, key=lambda value: (value.key, value.version))
        ]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_reference(
    project_id: uuid.UUID, payload: ReferenceCreateRequest, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        latest_version = session.scalar(
            select(Reference.version)
            .where(Reference.project_id == project_id, Reference.key == payload.key)
            .order_by(Reference.version.desc())
            .limit(1)
        )
        version = (latest_version or 0) + 1
        try:
            managed, checksum = _managed_copy(
                request.app.state.settings, project, payload.source_uri, payload.key, version
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        reference = Reference(
            project_id=project_id,
            key=payload.key,
            media_type=payload.media_type,
            source_uri=payload.source_uri,
            managed_path=managed,
            version=version,
            checksum=checksum,
            notes=payload.notes,
        )
        session.add(reference)
        session.commit()
        return {
            "id": reference.id,
            "key": reference.key,
            "version": reference.version,
            "managed_path": managed,
            "checksum": checksum,
            "is_locked": False,
            "is_active": True,
        }


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_reference(
    project_id: uuid.UUID,
    key: Annotated[str, Form(min_length=1, max_length=160)],
    media_type: Annotated[ReferenceMediaType, Form()],
    file: Annotated[UploadFile, File()],
    request: Request,
    notes: Annotated[str | None, Form()] = None,
) -> dict[str, object]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="uploaded file has no filename")
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        latest = session.scalar(
            select(Reference.version)
            .where(Reference.project_id == project_id, Reference.key == key)
            .order_by(Reference.version.desc())
            .limit(1)
        )
        version = (latest or 0) + 1
        destination_dir = (
            request.app.state.settings.resolved_project_root / "references" / str(project.id)
        )
        destination_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(file.filename).suffix.lower()
        destination = destination_dir / f"{key}.v{version}{suffix}"
        digest = hashlib.sha256()
        with destination.open("wb") as output:
            while chunk := await file.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
        reference = Reference(
            project_id=project_id,
            key=key,
            media_type=media_type,
            source_uri=f"upload:{file.filename}",
            managed_path=destination.relative_to(
                request.app.state.settings.resolved_project_root
            ).as_posix(),
            version=version,
            checksum=digest.hexdigest(),
            notes=notes,
        )
        # A key has one active version.  Creating a replacement promotes the
        # new immutable row and retires older versions without deleting them.
        for previous in session.scalars(
            select(Reference).where(
                Reference.project_id == project_id,
                Reference.key == key,
                Reference.is_active.is_(True),
            )
        ).all():
            previous.is_active = False
        session.add(reference)
        session.commit()
        return {
            "id": reference.id,
            "key": key,
            "version": version,
            "managed_path": reference.managed_path,
            "checksum": reference.checksum,
            "is_locked": False,
            "is_active": True,
        }


@router.patch("/{reference_id}")
def update_reference(
    project_id: uuid.UUID,
    reference_id: uuid.UUID,
    payload: ReferenceUpdateRequest,
    request: Request,
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="reference does not exist")
        if (
            item.is_locked
            or any(binding.is_active for binding in item.bindings)
            or item.preset_members
        ):
            raise HTTPException(
                status_code=409,
                detail="used or locked reference is immutable; create a new version",
            )
        if payload.key and payload.key != item.key:
            duplicate = session.scalar(
                select(Reference).where(
                    Reference.project_id == project_id,
                    Reference.key == payload.key,
                )
            )
            if duplicate is not None:
                raise HTTPException(status_code=409, detail="reference key already exists")
            item.key = payload.key
        item.tags_json = payload.tags
        item.notes = payload.notes
        for binding in item.bindings:
            if binding.is_active:
                binding.subject_key = payload.subject_key
                binding.speaker_key = payload.speaker_key
                binding.entity_label = payload.entity_label
        session.commit()
        return {"id": item.id, "tags": item.tags_json, "notes": item.notes}


@router.post("/{reference_id}/deactivate")
def deactivate_reference(
    project_id: uuid.UUID, reference_id: uuid.UUID, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="reference does not exist")
        if item.bindings:
            raise HTTPException(
                status_code=409, detail="bound reference must be replaced, not removed"
            )
        if item.is_locked:
            raise HTTPException(
                status_code=409, detail="locked reference must be replaced, not removed"
            )
        item.is_active = False
        session.commit()
        return {"id": item.id, "is_active": False}


@router.delete("/{reference_id}")
def delete_reference(
    project_id: uuid.UUID, reference_id: uuid.UUID, request: Request
) -> dict[str, object]:
    """Permanently remove only an unused, unlocked managed reference.

    Production evidence is immutable: anything bound or present in a
    Candidate snapshot must use the archive/deactivate path instead.
    """
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="reference does not exist")
        if item.is_locked or item.bindings or item.preset_members:
            raise HTTPException(
                status_code=409,
                detail="reference is in production use; archive it instead of deleting it",
            )
        for candidate in session.scalars(select(Candidate)).all():
            snapshot = candidate.workflow_snapshot_json or {}
            metadata = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
            frozen = metadata.get("reference_snapshot", []) if isinstance(metadata, dict) else []
            if any(
                isinstance(entry, dict) and str(entry.get("reference_id")) == str(item.id)
                for entry in frozen
                if isinstance(frozen, list)
            ):
                raise HTTPException(
                    status_code=409,
                    detail="reference is present in Candidate history; archive it instead",
                )
        managed_path = item.managed_path
        session.delete(item)
        session.commit()
        if managed_path:
            root = request.app.state.settings.resolved_project_root.resolve()
            path = (root / managed_path).resolve()
            if root in path.parents and path.is_file():
                path.unlink()
        return {"id": str(reference_id), "deleted": True}


@router.get("/workflows")
def list_project_workflows(project_id: uuid.UUID, request: Request) -> list[dict[str, object]]:
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        profiles = ensure_builtin_workflow_profiles(session, project)
        return [
            {
                "id": p.id,
                "key": p.key,
                "display_name": p.display_name,
                "version": p.version,
                "mode": p.mode,
                "template_filename": p.template_path,
                "capabilities": p.capabilities_json,
            }
            for p in profiles
        ]


@router.get("/{reference_id}/media")
def reference_media(
    project_id: uuid.UUID, reference_id: uuid.UUID, request: Request
) -> FileResponse:
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id or not item.managed_path:
            raise HTTPException(status_code=404, detail="reference media does not exist")
        root = request.app.state.settings.resolved_project_root.resolve()
        path = (root / item.managed_path).resolve()
        if root not in path.parents or not path.is_file():
            raise HTTPException(status_code=404, detail="reference media does not exist")
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if item.media_type is ReferenceMediaType.AUDIO and path.suffix.lower() == ".mp4":
            # Some validated H3 voice references are MP4 containers.  Keep
            # their semantic type as AUDIO in the domain, but serve the
            # container MIME so browser/Tauri video controls can inspect it.
            media_type = "video/mp4"
        return FileResponse(
            path,
            media_type=media_type,
            content_disposition_type="inline",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Accept-Ranges": "bytes",
                "X-H3-Reference-Version": str(item.version),
            },
        )


@router.post("/{reference_id}/lock")
def lock_reference(
    project_id: uuid.UUID, reference_id: uuid.UUID, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="reference does not exist")
        item.is_locked = True
        session.commit()
        return {"id": item.id, "is_locked": True}


@router.post("/{reference_id}/unlock")
def unlock_reference(
    project_id: uuid.UUID, reference_id: uuid.UUID, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="reference does not exist")
        if any(binding.is_active for binding in item.bindings):
            raise HTTPException(
                status_code=409, detail="bound reference is immutable; create a new version"
            )
        # Candidate snapshots are deliberately immutable.  Their JSON payload
        # contains the managed reference path/checksum, so a used version can
        # never be unlocked and edited in place.
        for candidate in session.scalars(select(Candidate)).all():
            snapshot = candidate.workflow_snapshot_json or {}
            metadata = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
            refs = metadata.get("reference_snapshot", []) if isinstance(metadata, dict) else []
            if any(
                isinstance(ref, dict)
                and (
                    ref.get("reference_id") == str(item.id)
                    or ref.get("input_path") == item.managed_path
                )
                for ref in refs
            ):
                raise HTTPException(
                    status_code=409,
                    detail="used reference version is immutable; create a new version",
                )
        item.is_locked = False
        session.commit()
        return {"id": item.id, "is_locked": False}


@router.post("/{reference_id}/bindings")
def bind_reference(
    project_id: uuid.UUID, reference_id: uuid.UUID, payload: BindingRequest, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        reference = session.get(Reference, reference_id)
        profile = session.get(WorkflowProfile, payload.workflow_profile_id)
        if (
            reference is None
            or reference.project_id != project_id
            or profile is None
            or profile.project_id != project_id
        ):
            raise HTTPException(
                status_code=404, detail="reference or workflow profile does not exist"
            )
        if not reference.is_active or not reference.is_locked:
            raise HTTPException(status_code=409, detail="reference must be locked before binding")
        capabilities = profile.capabilities_json or {}
        limits = {
            ReferenceSlotKind.PICTURE: int(capabilities.get("picture_slots", 0)),
            ReferenceSlotKind.AUDIO: int(capabilities.get("audio_slots", 0)),
            ReferenceSlotKind.VIDEO: int(capabilities.get("video_slots", 0)),
            ReferenceSlotKind.VIDEO_AUDIO: int(capabilities.get("paired_video_audio_slots", 0)),
        }
        if payload.slot_index > limits[payload.slot_kind]:
            raise HTTPException(status_code=422, detail="binding slot exceeds workflow capability")
        compatible = {
            ReferenceSlotKind.PICTURE: {ReferenceMediaType.IMAGE},
            ReferenceSlotKind.AUDIO: {ReferenceMediaType.AUDIO, ReferenceMediaType.VIDEO_AUDIO},
            ReferenceSlotKind.VIDEO: {ReferenceMediaType.VIDEO, ReferenceMediaType.VIDEO_AUDIO},
            ReferenceSlotKind.VIDEO_AUDIO: {ReferenceMediaType.VIDEO_AUDIO},
        }
        if reference.media_type not in compatible[payload.slot_kind]:
            raise HTTPException(
                status_code=422, detail="reference media type does not match slot kind"
            )
        active_bindings = session.scalars(
            select(ReferenceBinding).where(
                ReferenceBinding.workflow_profile_id == profile.id,
                ReferenceBinding.is_active.is_(True),
            )
        ).all()
        if any(
            binding.slot_kind is payload.slot_kind
            and binding.slot_index == payload.slot_index
            and binding.reference_id != reference.id
            for binding in active_bindings
        ):
            raise HTTPException(status_code=409, detail="workflow slot is already bound")
        if (
            payload.speaker_key
            and payload.entity_label
            and any(
                binding.is_locked
                and binding.speaker_key == payload.speaker_key
                and binding.entity_label != payload.entity_label
                for binding in active_bindings
            )
        ):
            raise HTTPException(status_code=422, detail="speaker maps to conflicting entities")
        if (
            payload.subject_key
            and payload.speaker_key
            and any(
                binding.is_locked
                and binding.subject_key == payload.subject_key
                and binding.speaker_key != payload.speaker_key
                for binding in active_bindings
            )
        ):
            raise HTTPException(status_code=422, detail="subject maps to conflicting speakers")
        binding = ReferenceBinding(
            reference_id=reference.id,
            workflow_profile_id=profile.id,
            subject_key=payload.subject_key,
            speaker_key=payload.speaker_key,
            entity_label=payload.entity_label,
            slot_kind=payload.slot_kind,
            slot_index=payload.slot_index,
            is_locked=True,
        )
        session.add(binding)
        session.commit()
        return {
            "id": binding.id,
            "is_locked": True,
            "slot_index": binding.slot_index,
            "speaker_key": binding.speaker_key,
            "entity_label": binding.entity_label,
        }
