from __future__ import annotations

import hashlib
import mimetypes
import shutil
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from h3_studio.audit_log import record_operator_audit
from h3_studio.db.models import (
    Candidate,
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Speaker,
    Subject,
    WorkflowProfile,
    WorkflowSet,
)
from h3_studio.domain.enums import ReferenceMediaType, ReferenceSlotKind, WorkflowRole
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    reference_preset_snapshot,
    resolve_effective_reference_preset,
    resolve_speaker,
    validate_reference_preset,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import WorkflowSetDefinition, WorkflowSetRegistry

router = APIRouter(
    prefix="/projects/{project_id}/reference-authority", tags=["reference-authority"]
)


class EntityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    entity_type: str = Field(default="CHARACTER", min_length=1, max_length=80)
    notes: str | None = None


class IdentityUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=240)
    notes: str | None = None


class SubjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    entity_id: uuid.UUID
    notes: str | None = None


class SpeakerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    subject_id: uuid.UUID
    notes: str | None = None


class PresetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)


class PresetUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=240)


class MemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_id: uuid.UUID
    slot_kind: ReferenceSlotKind
    slot_index: int = Field(ge=1)
    subject_id: uuid.UUID | None = None
    speaker_id: uuid.UUID | None = None
    role: str = Field(default="CUSTOM", min_length=1, max_length=80)
    is_primary_voice: bool = False
    notes: str | None = None


class TemplateImportEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160)
    source_uri: str = Field(min_length=1)
    media_type: ReferenceMediaType
    slot_kind: ReferenceSlotKind
    slot_index: int = Field(ge=1)
    role: str = Field(default="CUSTOM", min_length=1, max_length=80)
    subject_id: uuid.UUID | None = None
    speaker_id: uuid.UUID | None = None
    is_primary_voice: bool = False


class TemplateImportConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    entries: tuple[TemplateImportEntry, ...] = Field(min_length=1)


class ConfirmedPresetEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_key: str = Field(min_length=1, max_length=160)
    entity_name: str = Field(min_length=1, max_length=240)
    subject_key: str = Field(min_length=1, max_length=160)
    subject_name: str = Field(min_length=1, max_length=240)
    speaker_key: str = Field(min_length=1, max_length=160)
    speaker_name: str = Field(min_length=1, max_length=240)
    image_reference_key: str = Field(min_length=1, max_length=160)
    audio_reference_key: str = Field(min_length=1, max_length=160)
    image_slot: int = Field(ge=1, le=9)
    audio_slot: int = Field(ge=1, le=3)


class ConfirmedPresetRecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    entries: tuple[ConfirmedPresetEntry, ...] = Field(min_length=1)


def _entity_payload(item: Entity) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "key": item.key,
        "display_name": item.display_name,
        "entity_type": item.entity_type,
        "notes": item.notes,
        "archived_at": item.archived_at.isoformat() if item.archived_at else None,
    }


@router.get("")
def get_reference_authority(
    project_id: uuid.UUID,
    request: Request,
    episode_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        episode = session.get(Episode, episode_id) if episode_id else None
        if episode is not None and episode.project_id != project_id:
            raise HTTPException(status_code=422, detail="episode does not belong to project")
        manifest_registry = ManifestRegistry.load_builtin()
        manifests = manifest_registry.all()
        settings = dict(project.settings_json or {})
        sets = WorkflowSetRegistry.load_builtin(manifest_registry)

        raw_key = settings.get("workflow_set_key")
        definition = None
        if raw_key:
            target_key = str(raw_key).strip()
            try:
                definition = sets.get(target_key)
            except ValueError:
                db_set = session.scalar(
                    select(WorkflowSet).where(
                        WorkflowSet.key == target_key, WorkflowSet.is_archived.is_(False)
                    )
                )
                if db_set is not None:
                    definition = WorkflowSetDefinition(
                        schema_version=1,
                        key=db_set.key,
                        display_name=db_set.display_name,
                        description=db_set.description or "",
                        validation_state=db_set.validation_state,
                        roles={
                            WorkflowRole.START: db_set.start_profile_key,
                            WorkflowRole.CONTINUE: db_set.continue_profile_key,
                            WorkflowRole.SPEAKER_FIX: db_set.speaker_fix_profile_key,
                        },
                    )

        if definition is None:
            definition = next(
                (item for item in sets.all() if item.validation_state == "PRODUCTION_VALIDATED"),
                None,
            )

        start_profile = definition.roles.get(WorkflowRole.START) if definition else None
        selected_manifest: Any = None
        if start_profile:
            try:
                selected_manifest = manifest_registry.get(start_profile)
            except Exception:
                db_profile = session.scalar(
                    select(WorkflowProfile)
                    .where(
                        WorkflowProfile.key == start_profile, WorkflowProfile.is_active.is_(True)
                    )
                    .limit(1)
                )
                if db_profile is not None:
                    from types import SimpleNamespace

                    caps_dict = db_profile.capabilities_json or {}
                    selected_manifest = SimpleNamespace(
                        capabilities=SimpleNamespace(
                            picture_slots=caps_dict.get("picture_slots", 0),
                            video_slots=caps_dict.get("video_slots", 0),
                            audio_slots=caps_dict.get("audio_slots", 0),
                            paired_video_audio_slots=caps_dict.get("paired_video_audio_slots", 0),
                        )
                    )

        if selected_manifest is None:
            selected_manifest = next(iter(manifests), None)

        capability = {
            "picture_slots": (
                selected_manifest.capabilities.picture_slots if selected_manifest else 0
            ),
            "video_slots": (selected_manifest.capabilities.video_slots if selected_manifest else 0),
            "audio_slots": (selected_manifest.capabilities.audio_slots if selected_manifest else 0),
            "paired_video_audio_slots": (
                selected_manifest.capabilities.paired_video_audio_slots if selected_manifest else 0
            ),
            "paired_video_audio_state": (
                "SUPPORTED"
                if selected_manifest and selected_manifest.capabilities.paired_video_audio_slots
                else "PARTIAL"
            ),
        }
        presets = session.scalars(
            select(ReferencePreset)
            .where(ReferencePreset.project_id == project_id)
            .order_by(ReferencePreset.key, ReferencePreset.version)
        ).all()
        project_default = settings.get("default_reference_preset") or settings.get(
            "default_reference_preset_id"
        )
        episode_override = (
            (episode.settings_json or {}).get("default_reference_preset_id") if episode else None
        )
        effective = None
        with suppress(ReferenceAuthorityError):
            effective = resolve_effective_reference_preset(session, project_id, episode=episode)
        return {
            "capabilities": capability,
            "workflow_set_key": definition.key if definition else None,
            "workflow_profile_key": start_profile,
            "preset_resolution": {
                "project_default": str(project_default) if project_default else None,
                "episode_override": str(episode_override) if episode_override else None,
                "effective": str(effective.id) if effective else None,
            },
            "entities": [
                _entity_payload(item)
                for item in session.scalars(
                    select(Entity)
                    .where(Entity.project_id == project_id, Entity.archived_at.is_(None))
                    .order_by(Entity.key)
                ).all()
            ],
            "subjects": [
                {
                    "id": str(item.id),
                    "key": item.key,
                    "display_name": item.display_name,
                    "entity_id": str(item.entity_id),
                }
                for item in session.scalars(
                    select(Subject)
                    .where(Subject.project_id == project_id, Subject.archived_at.is_(None))
                    .order_by(Subject.key)
                ).all()
            ],
            "speakers": [
                {
                    "id": str(item.id),
                    "key": item.key,
                    "display_name": item.display_name,
                    "subject_id": str(item.subject_id),
                    "entity_id": str(item.entity_id),
                }
                for item in session.scalars(
                    select(Speaker)
                    .where(Speaker.project_id == project_id, Speaker.archived_at.is_(None))
                    .order_by(Speaker.key)
                ).all()
            ],
            "presets": [
                {
                    "id": str(item.id),
                    "key": item.key,
                    "display_name": item.display_name,
                    "version": item.version,
                    "is_active": item.is_active,
                    "is_locked": item.is_locked,
                    "source": item.source,
                    "members": [
                        {
                            "id": str(member.id),
                            "reference_id": str(member.reference_id),
                            "slot_kind": member.slot_kind.value,
                            "slot_index": member.slot_index,
                            "subject_id": str(member.subject_id) if member.subject_id else None,
                            "speaker_id": str(member.speaker_id) if member.speaker_id else None,
                            "role": member.role,
                            "is_primary_voice": member.is_primary_voice,
                        }
                        for member in item.members
                    ],
                }
                for item in presets
            ],
        }


@router.get("/template-defaults/preview")
def preview_template_defaults(
    project_id: uuid.UUID, profile_key: str, request: Request
) -> dict[str, Any]:
    """Inspect golden-template media references without mutating project state."""

    with request.app.state.session_factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="project does not exist")
    try:
        manifest = ManifestRegistry.load_builtin().get(profile_key)
        loaded = WorkflowTemplateLoader(
            request.app.state.settings.resolved_workflow_template_root
        ).load(manifest.template_filename)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail="validated template is unavailable") from exc
    suffixes = {".png", ".jpg", ".jpeg", ".webp", ".wav", ".mp3", ".mp4", ".mov", ".mkv"}
    candidates: list[dict[str, Any]] = []

    def visit(value: Any, node_id: str | None = None) -> None:
        if isinstance(value, dict):
            next_node = str(value.get("id", node_id)) if value.get("id") is not None else node_id
            for child in value.values():
                visit(child, next_node)
        elif isinstance(value, list):
            for child in value:
                visit(child, node_id)
        elif isinstance(value, str):
            path = Path(value).expanduser()
            if path.suffix.lower() in suffixes:
                candidates.append({"source": value, "exists": path.is_file(), "node": node_id})

    visit(loaded.document)
    return {
        "profile_key": profile_key,
        "template_filename": manifest.template_filename,
        "template_checksum": loaded.sha256,
        "mutated": False,
        "candidates": candidates,
    }


@router.get("/template-defaults/media")
def template_default_media(
    project_id: uuid.UUID,
    profile_key: str,
    source: str,
    request: Request,
) -> FileResponse:
    """Serve a detected template media reference for preview only."""
    with request.app.state.session_factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="project does not exist")
    preview = preview_template_defaults(project_id, profile_key, request)
    allowed = {
        str(item.get("source"))
        for item in preview.get("candidates", [])
        if isinstance(item, dict) and item.get("exists") is True
    }
    if source not in allowed:
        raise HTTPException(status_code=404, detail="template media is not available")
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise HTTPException(status_code=404, detail="template media is not available")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix.lower() == ".mp4":
        media_type = "audio/mp4" if "audio" in source.lower() else "video/mp4"
    return FileResponse(
        path,
        media_type=media_type,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/template-defaults/confirm", status_code=201)
def confirm_template_defaults(
    project_id: uuid.UUID,
    payload: TemplateImportConfirmRequest,
    request: Request,
) -> dict[str, Any]:
    """Explicitly import user-approved template media into managed storage.

    Identity fields are accepted only as explicit request data; filenames are
    never interpreted as Entity/Subject/Speaker authority.
    """

    from h3_studio.api.routes.references import _managed_copy

    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        latest_preset = (
            session.scalar(
                select(ReferencePreset.version)
                .where(
                    ReferencePreset.project_id == project_id,
                    ReferencePreset.key == payload.preset_key,
                )
                .order_by(ReferencePreset.version.desc())
                .limit(1)
            )
            or 0
        )
        preset = ReferencePreset(
            project_id=project_id,
            key=payload.preset_key,
            display_name=payload.display_name,
            version=latest_preset + 1,
            source="TEMPLATE_IMPORT",
        )
        session.add(preset)
        session.flush()
        imported: list[dict[str, Any]] = []
        for entry in payload.entries:
            if entry.subject_id is not None:
                subject = session.get(Subject, entry.subject_id)
                if subject is None or subject.project_id != project_id:
                    raise HTTPException(status_code=422, detail="template entry subject is invalid")
            if entry.speaker_id is not None:
                speaker = session.get(Speaker, entry.speaker_id)
                if speaker is None or speaker.project_id != project_id:
                    raise HTTPException(status_code=422, detail="template entry speaker is invalid")
            latest = (
                session.scalar(
                    select(Reference.version)
                    .where(Reference.project_id == project_id, Reference.key == entry.key)
                    .order_by(Reference.version.desc())
                    .limit(1)
                )
                or 0
            )
            try:
                managed_path, checksum = _managed_copy(
                    request.app.state.settings,
                    project,
                    entry.source_uri,
                    entry.key,
                    latest + 1,
                )
            except ValueError as exc:
                session.rollback()
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            reference = Reference(
                project_id=project_id,
                key=entry.key,
                media_type=entry.media_type,
                source_uri=entry.source_uri,
                managed_path=managed_path,
                version=latest + 1,
                checksum=checksum,
            )
            session.add(reference)
            session.flush()
            session.add(
                ReferencePresetMember(
                    preset_id=preset.id,
                    reference_id=reference.id,
                    subject_id=entry.subject_id,
                    speaker_id=entry.speaker_id,
                    slot_kind=entry.slot_kind,
                    slot_index=entry.slot_index,
                    role=entry.role,
                    is_primary_voice=entry.is_primary_voice,
                )
            )
            imported.append(
                {
                    "reference_id": str(reference.id),
                    "key": reference.key,
                    "version": reference.version,
                    "checksum": checksum,
                }
            )
        session.commit()
        return {
            "preset_id": str(preset.id),
            "preset_key": preset.key,
            "version": preset.version,
            "is_active": False,
            "is_locked": False,
            "imported": imported,
            "requires_review": True,
        }


@router.post("/entities", status_code=201)
def create_entity(
    project_id: uuid.UUID, payload: EntityRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        item = Entity(
            project_id=project_id,
            key=payload.key,
            display_name=payload.display_name,
            entity_type=payload.entity_type,
            notes=payload.notes,
        )
        session.add(item)
        session.commit()
        return _entity_payload(item)


@router.post("/subjects", status_code=201)
def create_subject(
    project_id: uuid.UUID, payload: SubjectRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        entity = session.get(Entity, payload.entity_id)
        if entity is None or entity.project_id != project_id:
            raise HTTPException(status_code=422, detail="entity does not belong to project")
        item = Subject(
            project_id=project_id,
            entity_id=entity.id,
            key=payload.key,
            display_name=payload.display_name,
            notes=payload.notes,
        )
        session.add(item)
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "entity_id": str(entity.id),
            "display_name": item.display_name,
        }


@router.patch("/entities/{entity_id}")
def update_entity(
    project_id: uuid.UUID, entity_id: uuid.UUID, payload: IdentityUpdateRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Entity, entity_id)
        if item is None or item.project_id != project_id or item.archived_at:
            raise HTTPException(status_code=404, detail="entity does not exist")
        if payload.display_name is not None:
            item.display_name = payload.display_name.strip()
        if payload.notes is not None:
            item.notes = payload.notes
        session.commit()
        return _entity_payload(item)


@router.post("/entities/{entity_id}/archive")
def archive_entity(project_id: uuid.UUID, entity_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Entity, entity_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="entity does not exist")
        if any(subject.archived_at is None for subject in item.subjects) or any(
            speaker.archived_at is None for speaker in item.speakers
        ):
            raise HTTPException(
                status_code=409,
                detail="entity has active subjects or speakers; archive those first",
            )
        item.archived_at = datetime.now(UTC)
        session.commit()
        return {"id": str(item.id), "archived_at": item.archived_at.isoformat()}


@router.post("/entities/{entity_id}/restore")
def restore_entity(project_id: uuid.UUID, entity_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Entity, entity_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="entity does not exist")
        item.archived_at = None
        session.commit()
        return _entity_payload(item)


@router.patch("/subjects/{subject_id}")
def update_subject(
    project_id: uuid.UUID, subject_id: uuid.UUID, payload: IdentityUpdateRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Subject, subject_id)
        if item is None or item.project_id != project_id or item.archived_at:
            raise HTTPException(status_code=404, detail="subject does not exist")
        if payload.display_name is not None:
            item.display_name = payload.display_name.strip()
        if payload.notes is not None:
            item.notes = payload.notes
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "display_name": item.display_name,
            "entity_id": str(item.entity_id),
        }


@router.post("/subjects/{subject_id}/archive")
def archive_subject(
    project_id: uuid.UUID, subject_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Subject, subject_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="subject does not exist")
        if any(speaker.archived_at is None for speaker in item.speakers) or any(
            member.is_active for member in item.preset_members
        ):
            raise HTTPException(
                status_code=409,
                detail="subject is still used by active speakers or preset bindings",
            )
        item.archived_at = datetime.now(UTC)
        session.commit()
        return {"id": str(item.id), "archived_at": item.archived_at.isoformat()}


@router.post("/subjects/{subject_id}/restore")
def restore_subject(
    project_id: uuid.UUID, subject_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Subject, subject_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="subject does not exist")
        entity = session.get(Entity, item.entity_id)
        if entity is None or entity.archived_at is not None:
            raise HTTPException(status_code=409, detail="restore the parent entity first")
        item.archived_at = None
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "display_name": item.display_name,
            "entity_id": str(item.entity_id),
        }


@router.post("/speakers", status_code=201)
def create_speaker(
    project_id: uuid.UUID, payload: SpeakerRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        subject = session.get(Subject, payload.subject_id)
        if subject is None or subject.project_id != project_id:
            raise HTTPException(status_code=422, detail="subject does not belong to project")
        item = Speaker(
            project_id=project_id,
            subject_id=subject.id,
            entity_id=subject.entity_id,
            key=payload.key,
            display_name=payload.display_name,
            notes=payload.notes,
        )
        session.add(item)
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "subject_id": str(subject.id),
            "entity_id": str(subject.entity_id),
            "display_name": item.display_name,
        }


@router.patch("/speakers/{speaker_id}")
def update_speaker(
    project_id: uuid.UUID, speaker_id: uuid.UUID, payload: IdentityUpdateRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Speaker, speaker_id)
        if item is None or item.project_id != project_id or item.archived_at:
            raise HTTPException(status_code=404, detail="speaker does not exist")
        if payload.display_name is not None:
            item.display_name = payload.display_name.strip()
        if payload.notes is not None:
            item.notes = payload.notes
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "display_name": item.display_name,
            "subject_id": str(item.subject_id),
            "entity_id": str(item.entity_id),
        }


@router.post("/speakers/{speaker_id}/archive")
def archive_speaker(
    project_id: uuid.UUID, speaker_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Speaker, speaker_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="speaker does not exist")
        if any(member.is_active for member in item.preset_members):
            raise HTTPException(
                status_code=409, detail="speaker is still used by an active preset binding"
            )
        item.archived_at = datetime.now(UTC)
        session.commit()
        return {"id": str(item.id), "archived_at": item.archived_at.isoformat()}


@router.post("/speakers/{speaker_id}/restore")
def restore_speaker(
    project_id: uuid.UUID, speaker_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Speaker, speaker_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="speaker does not exist")
        subject = session.get(Subject, item.subject_id)
        if subject is None or subject.archived_at is not None:
            raise HTTPException(status_code=409, detail="restore the parent subject first")
        item.archived_at = None
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "display_name": item.display_name,
            "subject_id": str(item.subject_id),
            "entity_id": str(item.entity_id),
        }


@router.post("/presets", status_code=201)
def create_preset(
    project_id: uuid.UUID, payload: PresetRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        latest = (
            session.scalar(
                select(ReferencePreset.version)
                .where(ReferencePreset.project_id == project_id, ReferencePreset.key == payload.key)
                .order_by(ReferencePreset.version.desc())
                .limit(1)
            )
            or 0
        )
        item = ReferencePreset(
            project_id=project_id,
            key=payload.key,
            display_name=payload.display_name,
            version=latest + 1,
        )
        session.add(item)
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "display_name": item.display_name,
            "version": item.version,
            "is_active": item.is_active,
            "is_locked": item.is_locked,
            "members": [],
        }


@router.post("/presets/recover-confirmed-mapping")
def recover_confirmed_mapping(
    project_id: uuid.UUID,
    payload: ConfirmedPresetRecoveryRequest,
    request: Request,
) -> dict[str, Any]:
    """Create a current preset from explicit operator-confirmed bindings."""
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        project_candidates = [
            candidate
            for candidate in session.scalars(select(Candidate)).all()
            if candidate.clip.episode.project_id == project_id
        ]
        if project_candidates:
            raise HTTPException(
                status_code=409,
                detail="project has Candidate history; refusing to rewrite Reference evidence",
            )
        existing = session.scalar(
            select(ReferencePreset)
            .where(ReferencePreset.project_id == project_id, ReferencePreset.key == payload.key)
            .order_by(ReferencePreset.version.desc())
            .limit(1)
        )
        if existing is not None:
            project.settings_json = {
                **dict(project.settings_json or {}),
                "default_reference_preset": existing.key,
            }
            session.commit()
            return {"id": str(existing.id), "key": existing.key, "recovered": False}
        if len({entry.image_slot for entry in payload.entries}) != len(payload.entries):
            raise HTTPException(status_code=422, detail="duplicate picture slot")
        if len({entry.audio_slot for entry in payload.entries}) != len(payload.entries):
            raise HTTPException(status_code=422, detail="duplicate audio slot")

        resolved: list[tuple[ConfirmedPresetEntry, Subject, Speaker, Reference, Reference]] = []
        for entry in payload.entries:
            entity = session.scalar(
                select(Entity).where(
                    Entity.project_id == project_id, Entity.key == entry.entity_key
                )
            )
            if entity is None:
                entity = Entity(
                    project_id=project_id,
                    key=entry.entity_key,
                    display_name=entry.entity_name,
                    entity_type="CHARACTER",
                )
                session.add(entity)
                session.flush()
            subject = session.scalar(
                select(Subject).where(
                    Subject.project_id == project_id, Subject.key == entry.subject_key
                )
            )
            if subject is None:
                subject = Subject(
                    project_id=project_id,
                    entity_id=entity.id,
                    key=entry.subject_key,
                    display_name=entry.subject_name,
                )
                session.add(subject)
                session.flush()
            elif subject.entity_id != entity.id:
                raise HTTPException(
                    status_code=409, detail=f"subject parent mismatch: {entry.subject_key}"
                )
            speaker = session.scalar(
                select(Speaker).where(
                    Speaker.project_id == project_id, Speaker.key == entry.speaker_key
                )
            )
            if speaker is None:
                speaker = Speaker(
                    project_id=project_id,
                    subject_id=subject.id,
                    entity_id=entity.id,
                    key=entry.speaker_key,
                    display_name=entry.speaker_name,
                )
                session.add(speaker)
                session.flush()
            elif speaker.subject_id != subject.id or speaker.entity_id != entity.id:
                raise HTTPException(
                    status_code=409, detail=f"speaker parent mismatch: {entry.speaker_key}"
                )
            found: list[Reference] = []
            for reference_key, media_type in (
                (entry.image_reference_key, ReferenceMediaType.IMAGE),
                (entry.audio_reference_key, ReferenceMediaType.AUDIO),
            ):
                reference = session.scalar(
                    select(Reference)
                    .where(
                        Reference.project_id == project_id,
                        Reference.key == reference_key,
                        Reference.is_active.is_(True),
                    )
                    .order_by(Reference.version.desc())
                    .limit(1)
                )
                if reference is None or reference.media_type is not media_type:
                    raise HTTPException(
                        status_code=409,
                        detail=f"missing or incompatible reference: {reference_key}",
                    )
                managed = (
                    request.app.state.settings.resolved_project_root / reference.managed_path
                    if reference.managed_path
                    else None
                )
                if managed is None or not managed.is_file():
                    source = (
                        request.app.state.settings.comfyui_input_root
                        / Path(reference.source_uri).name
                    ).resolve()
                    if not source.is_file():
                        raise HTTPException(
                            status_code=409, detail=f"managed media unavailable: {reference_key}"
                        )
                    destination_dir = (
                        request.app.state.settings.resolved_project_root
                        / "references"
                        / str(project_id)
                    )
                    destination_dir.mkdir(parents=True, exist_ok=True)
                    destination = (
                        destination_dir
                        / f"{reference.key}.v{reference.version}{source.suffix.lower()}"
                    )
                    shutil.copy2(source, destination)
                    reference.managed_path = destination.relative_to(
                        request.app.state.settings.resolved_project_root
                    ).as_posix()
                    reference.checksum = hashlib.sha256(destination.read_bytes()).hexdigest()
                reference.is_locked = True
                found.append(reference)
            resolved.append((entry, subject, speaker, found[0], found[1]))

        preset = ReferencePreset(
            project_id=project_id,
            key=payload.key,
            display_name=payload.display_name,
            version=1,
            is_active=True,
            is_locked=True,
            source="RECOVERED_FROM_OPERATOR_CONFIRMED_REFERENCE_MAPPING",
        )
        session.add(preset)
        session.flush()
        for entry, subject, speaker, image, audio in resolved:
            session.add_all(
                [
                    ReferencePresetMember(
                        preset_id=preset.id,
                        reference_id=image.id,
                        subject_id=subject.id,
                        slot_kind=ReferenceSlotKind.PICTURE,
                        slot_index=entry.image_slot,
                        role="CHARACTER_IDENTITY",
                    ),
                    ReferencePresetMember(
                        preset_id=preset.id,
                        reference_id=audio.id,
                        subject_id=subject.id,
                        speaker_id=speaker.id,
                        slot_kind=ReferenceSlotKind.AUDIO,
                        slot_index=entry.audio_slot,
                        role="VOICE",
                        is_primary_voice=True,
                    ),
                ]
            )
        project.settings_json = {
            **dict(project.settings_json or {}),
            "default_reference_preset": preset.key,
        }
        record_operator_audit(
            session,
            action="reference_preset_recover_confirmed_mapping",
            source=request.headers.get("x-h3-source", "DESKTOP"),
            actor_id=request.headers.get("x-h3-actor-id"),
            resource_type="reference_preset",
            resource_id=str(preset.id),
            outcome="SUCCEEDED",
            detail={"provenance": preset.source},
        )
        session.commit()
        return {
            "id": str(preset.id),
            "key": preset.key,
            "recovered": True,
            "provenance": preset.source,
        }


@router.patch("/presets/{preset_id}")
def update_preset(
    project_id: uuid.UUID,
    preset_id: uuid.UUID,
    payload: PresetUpdateRequest,
    request: Request,
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(ReferencePreset, preset_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        if item.is_locked:
            raise HTTPException(status_code=409, detail="locked preset is immutable")
        if payload.display_name is not None:
            item.display_name = payload.display_name
        session.commit()
        return {
            "id": str(item.id),
            "key": item.key,
            "display_name": item.display_name,
            "version": item.version,
            "is_active": item.is_active,
            "is_locked": item.is_locked,
        }


@router.post("/presets/{preset_id}/duplicate", status_code=201)
def duplicate_preset(
    project_id: uuid.UUID,
    preset_id: uuid.UUID,
    request: Request,
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        source = session.get(ReferencePreset, preset_id)
        if source is None or source.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        latest = (
            session.scalar(
                select(ReferencePreset.version)
                .where(ReferencePreset.project_id == project_id, ReferencePreset.key == source.key)
                .order_by(ReferencePreset.version.desc())
                .limit(1)
            )
            or source.version
        )
        copy = ReferencePreset(
            project_id=project_id,
            key=source.key,
            display_name=f"{source.display_name} copy",
            version=latest + 1,
            source="DUPLICATE",
        )
        session.add(copy)
        session.flush()
        for member in source.members:
            if member.is_active:
                session.add(
                    ReferencePresetMember(
                        preset_id=copy.id,
                        reference_id=member.reference_id,
                        subject_id=member.subject_id,
                        speaker_id=member.speaker_id,
                        slot_kind=member.slot_kind,
                        slot_index=member.slot_index,
                        role=member.role,
                        is_primary_voice=member.is_primary_voice,
                        notes=member.notes,
                    )
                )
        session.commit()
        return {
            "id": str(copy.id),
            "key": copy.key,
            "display_name": copy.display_name,
            "version": copy.version,
            "is_active": False,
            "is_locked": False,
        }


@router.post("/presets/{preset_id}/archive")
def archive_preset(
    project_id: uuid.UUID,
    preset_id: uuid.UUID,
    request: Request,
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(ReferencePreset, preset_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        item.is_active = False
        item.source = "ARCHIVED"
        session.commit()
        return {"id": str(item.id), "is_active": False, "source": item.source}


@router.post("/presets/{preset_id}/members", status_code=201)
def add_preset_member(
    project_id: uuid.UUID, preset_id: uuid.UUID, payload: MemberRequest, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        reference = session.get(Reference, payload.reference_id)
        if (
            preset is None
            or preset.project_id != project_id
            or reference is None
            or reference.project_id != project_id
        ):
            raise HTTPException(status_code=404, detail="preset or reference does not exist")
        if preset.is_locked:
            raise HTTPException(status_code=409, detail="locked preset is immutable")
        if payload.subject_id is not None:
            subject = session.get(Subject, payload.subject_id)
            if subject is None or subject.project_id != project_id:
                raise HTTPException(status_code=422, detail="subject does not belong to project")
        if payload.speaker_id is not None:
            speaker = session.get(Speaker, payload.speaker_id)
            if (
                speaker is None
                or speaker.project_id != project_id
                or speaker.subject_id != payload.subject_id
            ):
                raise HTTPException(
                    status_code=422, detail="speaker must belong to the selected subject"
                )
        expected_media = {
            ReferenceSlotKind.PICTURE: ReferenceMediaType.IMAGE,
            ReferenceSlotKind.VIDEO: ReferenceMediaType.VIDEO,
            ReferenceSlotKind.AUDIO: ReferenceMediaType.AUDIO,
        }[payload.slot_kind]
        if reference.media_type is not expected_media:
            raise HTTPException(
                status_code=422,
                detail=f"{payload.slot_kind.value} slots require {expected_media.value} references",
            )
        member = session.scalar(
            select(ReferencePresetMember).where(
                ReferencePresetMember.preset_id == preset.id,
                ReferencePresetMember.slot_kind == payload.slot_kind,
                ReferencePresetMember.slot_index == payload.slot_index,
            )
        )
        if member is None:
            member = ReferencePresetMember(preset_id=preset.id)
            session.add(member)
        member.reference_id = reference.id
        member.subject_id = payload.subject_id
        member.speaker_id = payload.speaker_id
        member.slot_kind = payload.slot_kind
        member.slot_index = payload.slot_index
        member.role = payload.role
        member.is_primary_voice = payload.is_primary_voice
        member.notes = payload.notes
        member.is_active = True
        try:
            session.commit()
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail="preset slot is already occupied") from exc
        return {
            "id": str(member.id),
            "slot_kind": member.slot_kind.value,
            "slot_index": member.slot_index,
            "reference_id": str(member.reference_id),
        }


@router.delete("/presets/{preset_id}/members/{member_id}")
def remove_preset_member(
    project_id: uuid.UUID,
    preset_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        member = session.get(ReferencePresetMember, member_id)
        if (
            preset is None
            or preset.project_id != project_id
            or member is None
            or member.preset_id != preset_id
        ):
            raise HTTPException(status_code=404, detail="preset member does not exist")
        if preset.is_locked:
            raise HTTPException(status_code=409, detail="locked preset is immutable")
        member.is_active = False
        session.commit()
        return {"id": str(member.id), "is_active": False}


@router.post("/presets/{preset_id}/validate")
def validate_preset(
    project_id: uuid.UUID, preset_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        if preset is None or preset.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        return validate_reference_preset(session, preset).model_dump(mode="json")


@router.post("/presets/{preset_id}/activate")
def activate_preset(
    project_id: uuid.UUID, preset_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        if preset is None or preset.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        readiness = validate_reference_preset(session, preset)
        if readiness.status == "BLOCKING":
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "preset is not production-ready",
                    "readiness": readiness.model_dump(mode="json"),
                },
            )
        for item in session.scalars(
            select(ReferencePreset).where(
                ReferencePreset.project_id == project_id,
                ReferencePreset.key == preset.key,
                ReferencePreset.is_active.is_(True),
            )
        ).all():
            item.is_active = False
        preset.is_active = True
        preset.is_locked = True
        project = session.get(Project, project_id)
        settings = dict(project.settings_json or {}) if project else {}
        settings["default_reference_preset"] = preset.key
        if project:
            project.settings_json = settings
        session.commit()
        return {
            "id": str(preset.id),
            "key": preset.key,
            "version": preset.version,
            "is_active": True,
            "is_locked": True,
        }


@router.get("/presets/{preset_id}/readiness")
def preset_readiness(
    project_id: uuid.UUID, preset_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        if preset is None or preset.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        return validate_reference_preset(session, preset).model_dump(mode="json")


@router.get("/presets/{preset_id}/snapshot")
def preset_snapshot(
    project_id: uuid.UUID, preset_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        if preset is None or preset.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        try:
            return reference_preset_snapshot(session, preset)
        except ReferenceAuthorityError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


class PresetRecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate_id: uuid.UUID
    key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)


@router.post("/presets/restore-from-candidate")
def restore_preset_from_candidate(
    project_id: uuid.UUID, payload: PresetRecoveryRequest, request: Request
) -> dict[str, Any]:
    """Recreate a working preset only from an exact immutable Candidate snapshot."""
    with request.app.state.session_factory() as session:
        candidate = session.get(Candidate, payload.candidate_id)
        if candidate is None or candidate.clip.episode.project_id != project_id:
            raise HTTPException(status_code=404, detail="candidate does not exist for this project")
        metadata = (candidate.workflow_snapshot_json or {}).get("metadata", {})
        snapshot = metadata.get("reference_preset_snapshot") if isinstance(metadata, dict) else None
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("members"), list):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "HISTORICAL_SNAPSHOT_UNAVAILABLE",
                    "message": "Candidate has no exact immutable reference preset snapshot.",
                },
            )
        members = snapshot["members"]
        if not members:
            raise HTTPException(status_code=409, detail="historical snapshot has no members")
        existing_version = session.scalar(
            select(ReferencePreset.version)
            .where(ReferencePreset.project_id == project_id, ReferencePreset.key == payload.key)
            .order_by(ReferencePreset.version.desc())
            .limit(1)
        )
        preset = ReferencePreset(
            project_id=project_id,
            key=payload.key,
            display_name=payload.display_name,
            version=(existing_version or 0) + 1,
            is_active=False,
            is_locked=False,
            source="HISTORICAL_SNAPSHOT",
        )
        session.add(preset)
        session.flush()
        for item in members:
            if not isinstance(item, dict):
                raise HTTPException(status_code=409, detail="historical snapshot member is invalid")
            try:
                reference_id = uuid.UUID(str(item["reference_id"]))
                slot_kind = ReferenceSlotKind(str(item["slot_kind"]))
                slot_index = int(item["slot_index"])
            except (KeyError, TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=409, detail="historical snapshot member is invalid"
                ) from exc
            reference = session.get(Reference, reference_id)
            if (
                reference is None
                or reference.project_id != project_id
                or reference.version != int(item.get("reference_version", -1))
                or reference.checksum != item.get("checksum")
                or not reference.managed_path
                or not Path(reference.managed_path).is_file()
            ):
                raise HTTPException(
                    status_code=409,
                    detail=f"historical reference evidence is unavailable: {reference_id}",
                )
            session.add(
                ReferencePresetMember(
                    preset_id=preset.id,
                    reference_id=reference.id,
                    slot_kind=slot_kind,
                    slot_index=slot_index,
                    subject_id=uuid.UUID(item["subject_id"]) if item.get("subject_id") else None,
                    speaker_id=uuid.UUID(item["speaker_id"]) if item.get("speaker_id") else None,
                    role=str(item.get("role") or "CUSTOM"),
                    is_primary_voice=False,
                    is_active=True,
                )
            )
        session.commit()
        return {
            "id": str(preset.id),
            "key": preset.key,
            "version": preset.version,
            "source": preset.source,
        }


@router.get("/speakers/{speaker_key}/resolve")
def resolve_speaker_binding(
    project_id: uuid.UUID, speaker_key: str, preset_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        preset = session.get(ReferencePreset, preset_id)
        if preset is None or preset.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")
        try:
            return resolve_speaker(session, preset, speaker_key).model_dump(mode="json")
        except ReferenceAuthorityError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/references/{reference_id}/activate")
def activate_reference_version(
    project_id: uuid.UUID, reference_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Reference, reference_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="reference does not exist")

        all_versions = session.scalars(
            select(Reference).where(Reference.project_id == project_id, Reference.key == item.key)
        ).all()
        for v in all_versions:
            v.is_active = v.id == item.id
        session.commit()
        return {"id": str(item.id), "key": item.key, "is_active": True}


@router.delete("/entities/{entity_id}")
def delete_entity(project_id: uuid.UUID, entity_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Entity, entity_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="entity does not exist")

        # Check dependencies
        for member_item in item.speakers + item.subjects:
            used_member = session.scalar(
                select(ReferencePresetMember)
                .where(
                    (ReferencePresetMember.subject_id == member_item.id)
                    | (ReferencePresetMember.speaker_id == member_item.id)
                )
                .limit(1)
            )
            if used_member is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Entity is referenced via its Subject/Speaker in Preset members; archive it instead.",
                )

        # Check Candidates
        candidates = session.scalars(select(Candidate)).all()
        for cand in candidates:
            if cand.clip.episode.project_id == project_id:
                snapshot = cand.workflow_snapshot_json or {}
                meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                for ref in refs:
                    if isinstance(ref, dict) and (
                        ref.get("entity_label") == item.display_name
                        or ref.get("entity_key") == item.key
                    ):
                        raise HTTPException(
                            status_code=409,
                            detail="Entity has historical usage in production Candidates; archive it instead.",
                        )

        session.delete(item)
        session.commit()
        return {"id": str(entity_id), "deleted": True}


@router.delete("/subjects/{subject_id}")
def delete_subject(
    project_id: uuid.UUID, subject_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Subject, subject_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="subject does not exist")

        used_member = session.scalar(
            select(ReferencePresetMember)
            .where(ReferencePresetMember.subject_id == subject_id)
            .limit(1)
        )
        if used_member is not None:
            raise HTTPException(
                status_code=409,
                detail="Subject is used in ReferencePresetMember slot assignments; archive it instead.",
            )

        candidates = session.scalars(select(Candidate)).all()
        for cand in candidates:
            if cand.clip.episode.project_id == project_id:
                snapshot = cand.workflow_snapshot_json or {}
                meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                for ref in refs:
                    if isinstance(ref, dict) and ref.get("subject_key") == item.key:
                        raise HTTPException(
                            status_code=409,
                            detail="Subject is historically referenced in production Candidates; archive it instead.",
                        )

        session.delete(item)
        session.commit()
        return {"id": str(subject_id), "deleted": True}


@router.delete("/speakers/{speaker_id}")
def delete_speaker(
    project_id: uuid.UUID, speaker_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(Speaker, speaker_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="speaker does not exist")

        used_member = session.scalar(
            select(ReferencePresetMember)
            .where(ReferencePresetMember.speaker_id == speaker_id)
            .limit(1)
        )
        if used_member is not None:
            raise HTTPException(
                status_code=409,
                detail="Speaker is used in ReferencePresetMember slot assignments; archive it instead.",
            )

        candidates = session.scalars(select(Candidate)).all()
        for cand in candidates:
            if cand.clip.episode.project_id == project_id:
                snapshot = cand.workflow_snapshot_json or {}
                meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                for ref in refs:
                    if isinstance(ref, dict) and ref.get("speaker_key") == item.key:
                        raise HTTPException(
                            status_code=409,
                            detail="Speaker is historically referenced in production Candidates; archive it instead.",
                        )

        session.delete(item)
        session.commit()
        return {"id": str(speaker_id), "deleted": True}


@router.delete("/presets/{preset_id}")
def delete_preset(project_id: uuid.UUID, preset_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        item = session.get(ReferencePreset, preset_id)
        if item is None or item.project_id != project_id:
            raise HTTPException(status_code=404, detail="preset does not exist")

        project = session.get(Project, project_id)
        if (
            project
            and project.settings_json
            and project.settings_json.get("default_reference_preset") == item.key
        ):
            raise HTTPException(
                status_code=409,
                detail="Preset is currently used as the Project default reference preset; change the default first.",
            )

        episodes_using = session.scalars(
            select(Episode).where(Episode.project_id == project_id)
        ).all()
        for ep in episodes_using:
            if ep.settings_json and ep.settings_json.get("default_reference_preset_id") == str(
                item.id
            ):
                raise HTTPException(
                    status_code=409, detail=f"Preset is used as an override in Episode '{ep.title}'"
                )

        candidates = session.scalars(select(Candidate)).all()
        for cand in candidates:
            if cand.clip.episode.project_id == project_id:
                snapshot = cand.workflow_snapshot_json or {}
                meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                if isinstance(meta, dict) and str(meta.get("reference_preset_id")) == str(item.id):
                    raise HTTPException(
                        status_code=409,
                        detail="Preset is historically referenced in production Candidates; archive it instead.",
                    )

        session.delete(item)
        session.commit()
        return {"id": str(preset_id), "deleted": True}


@router.get("/usage")
def get_usage_dependencies(
    project_id: uuid.UUID, kind: str, target_id: uuid.UUID, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")

        project_defaults: list[str] = []
        episode_overrides: list[str] = []
        preset_mappings: list[str] = []
        historical_candidates: list[str] = []

        candidates = session.scalars(select(Candidate)).all()
        project_candidates = [c for c in candidates if c.clip.episode.project_id == project_id]

        if kind == "preset":
            item = session.get(ReferencePreset, target_id)
            if item:
                if project.settings_json and (
                    project.settings_json.get("default_reference_preset") == item.key
                    or project.settings_json.get("default_reference_preset_id") == str(item.id)
                ):
                    project_defaults.append("Project Default Reference Preset")

                episodes = session.scalars(
                    select(Episode).where(Episode.project_id == project_id)
                ).all()
                for ep in episodes:
                    if ep.settings_json and ep.settings_json.get(
                        "default_reference_preset_id"
                    ) == str(item.id):
                        episode_overrides.append(f"Episode '{ep.title}' preset override")

                for cand in project_candidates:
                    snapshot = cand.workflow_snapshot_json or {}
                    meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                    if isinstance(meta, dict) and str(meta.get("reference_preset_id")) == str(
                        item.id
                    ):
                        historical_candidates.append(
                            f"Candidate (Clip {cand.clip.clip_index}, Candidate {cand.display_name or cand.id})"
                        )

        elif kind == "entity":
            item = session.get(Entity, target_id)
            if item:
                subjects = [s.id for s in item.subjects]
                speakers = [sp.id for sp in item.speakers]
                members = []
                if subjects or speakers:
                    conds = []
                    if subjects:
                        conds.append(ReferencePresetMember.subject_id.in_(subjects))
                    if speakers:
                        conds.append(ReferencePresetMember.speaker_id.in_(speakers))
                    from sqlalchemy import or_

                    members = session.scalars(
                        select(ReferencePresetMember).where(or_(*conds))
                    ).all()
                for m in members:
                    preset_mappings.append(
                        f"Preset '{m.preset.display_name}' ({m.slot_kind.value} {m.slot_index})"
                    )

                for cand in project_candidates:
                    snapshot = cand.workflow_snapshot_json or {}
                    meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                    refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                    for r in refs if isinstance(refs, list) else []:
                        if isinstance(r, dict) and (
                            r.get("entity_label") == item.display_name
                            or r.get("entity_key") == item.key
                        ):
                            historical_candidates.append(
                                f"Candidate (Clip {cand.clip.clip_index}, Candidate {cand.display_name or cand.id})"
                            )

        elif kind == "subject":
            item = session.get(Subject, target_id)
            if item:
                members = session.scalars(
                    select(ReferencePresetMember).where(ReferencePresetMember.subject_id == item.id)
                ).all()
                for m in members:
                    preset_mappings.append(
                        f"Preset '{m.preset.display_name}' ({m.slot_kind.value} {m.slot_index})"
                    )

                for cand in project_candidates:
                    snapshot = cand.workflow_snapshot_json or {}
                    meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                    refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                    for r in refs if isinstance(refs, list) else []:
                        if isinstance(r, dict) and r.get("subject_key") == item.key:
                            historical_candidates.append(
                                f"Candidate (Clip {cand.clip.clip_index}, Candidate {cand.display_name or cand.id})"
                            )

        elif kind == "speaker":
            item = session.get(Speaker, target_id)
            if item:
                members = session.scalars(
                    select(ReferencePresetMember).where(ReferencePresetMember.speaker_id == item.id)
                ).all()
                for m in members:
                    preset_mappings.append(
                        f"Preset '{m.preset.display_name}' ({m.slot_kind.value} {m.slot_index})"
                    )

                for cand in project_candidates:
                    snapshot = cand.workflow_snapshot_json or {}
                    meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                    refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                    for r in refs if isinstance(refs, list) else []:
                        if isinstance(r, dict) and r.get("speaker_key") == item.key:
                            historical_candidates.append(
                                f"Candidate (Clip {cand.clip.clip_index}, Candidate {cand.display_name or cand.id})"
                            )

        elif kind == "reference":
            item = session.get(Reference, target_id)
            if item:
                members = session.scalars(
                    select(ReferencePresetMember).where(
                        ReferencePresetMember.reference_id == item.id
                    )
                ).all()
                for m in members:
                    preset_mappings.append(
                        f"Preset '{m.preset.display_name}' ({m.slot_kind.value} {m.slot_index})"
                    )

                for cand in project_candidates:
                    snapshot = cand.workflow_snapshot_json or {}
                    meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                    refs = meta.get("reference_snapshot", []) if isinstance(meta, dict) else []
                    for r in refs if isinstance(refs, list) else []:
                        if isinstance(r, dict) and str(r.get("reference_id")) == str(item.id):
                            historical_candidates.append(
                                f"Candidate (Clip {cand.clip.clip_index}, Candidate {cand.display_name or cand.id})"
                            )

        return {
            "project_defaults": project_defaults,
            "episode_overrides": episode_overrides,
            "preset_mappings": preset_mappings,
            "historical_candidates": historical_candidates,
            "has_dependencies": bool(
                project_defaults or episode_overrides or preset_mappings or historical_candidates
            ),
        }
