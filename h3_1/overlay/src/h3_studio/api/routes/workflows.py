# backend/src/h3_studio/api/routes/workflows.py
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    ApplicationSettings,
    Candidate,
    Episode,
    Project,
    WorkflowProfile,
    WorkflowSet,
)
from h3_studio.domain.enums import WorkflowMode
from h3_studio.workflows.errors import WorkflowLoadError, WorkflowManifestError
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import (
    ManifestRegistry,
    SemanticManifest,
    validate_manifest_against_workflow,
)
from h3_studio.workflows.registry import WorkflowSetRegistry

router = APIRouter(prefix="/projects/{project_id}/workflows", tags=["workflows"])

# Default source folders helper matching application_settings
DEFAULTS_FOLDERS = ["/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom/"]


class SourceFoldersUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folders: list[str]


class WorkflowSetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=160, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=240)
    description: str | None = None
    start_profile_key: str = Field(min_length=1)
    continue_profile_key: str = Field(min_length=1)
    speaker_fix_profile_key: str = Field(min_length=1)


class WorkflowSetPatchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    start_profile_key: str | None = None
    continue_profile_key: str | None = None
    speaker_fix_profile_key: str | None = None


class RegisterWorkflowPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder: str
    filename: str
    key: str = Field(min_length=1, max_length=160, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1, max_length=240)


def _get_folders(session: Session) -> list[str]:
    row = session.scalar(
        select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
    )
    if row is None:
        return list(DEFAULTS_FOLDERS)
    settings = dict(row.settings_json or {})
    return list(settings.get("workflow_source_folders", DEFAULTS_FOLDERS))


def _save_folders(session: Session, folders: list[str]) -> None:
    row = session.scalar(
        select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
    )
    if row is None:
        row = ApplicationSettings(
            scope_key="default", settings_json={"workflow_source_folders": folders}
        )
        session.add(row)
    else:
        settings = dict(row.settings_json or {})
        settings["workflow_source_folders"] = folders
        row.settings_json = settings
    session.flush()


def _get_profile_mode(session: Session, profile_key: str) -> WorkflowMode | None:
    # Check DB
    profile = session.scalar(
        select(WorkflowProfile)
        .where(WorkflowProfile.key == profile_key, WorkflowProfile.is_active.is_(True))
        .limit(1)
    )
    if profile is not None:
        return profile.mode

    # Check builtin manifest
    try:
        manifest = ManifestRegistry.load_builtin().get(profile_key)
        return manifest.workflow_mode
    except Exception:
        return None


@router.get("/registry")
def list_workflow_registry(project_id: uuid.UUID, request: Request) -> list[dict[str, Any]]:
    with request.app.state.session_factory() as session:
        # DB registered profiles
        db_profiles = session.scalars(
            select(WorkflowProfile).where(
                WorkflowProfile.project_id == project_id, WorkflowProfile.is_active.is_(True)
            )
        ).all()

        results = []
        # Add DB ones
        seen_keys = set()
        for p in db_profiles:
            seen_keys.add(p.key)
            results.append(
                {
                    "id": str(p.id),
                    "key": p.key,
                    "display_name": p.display_name,
                    "mode": p.mode.value,
                    "template_path": p.template_path,
                    "manifest_path": p.manifest_path,
                    "checksum": p.template_checksum,
                    "capabilities": p.capabilities_json,
                    "is_locked": p.is_locked,
                    "is_active": p.is_active,
                    "validation_state": "PRODUCTION_READY" if p.is_active else "INVALID",
                    "source_type": "REGISTERED",
                }
            )

        # Add remaining builtin manifests not in DB
        builtin_manifests = ManifestRegistry.load_builtin().all()
        for m in builtin_manifests:
            if m.profile_key in seen_keys:
                continue
            results.append(
                {
                    "id": None,
                    "key": m.profile_key,
                    "display_name": m.profile_key,
                    "mode": m.workflow_mode.value,
                    "template_path": m.template_filename,
                    "manifest_path": f"builtin:{m.profile_key}",
                    "checksum": None,
                    "capabilities": m.capabilities.model_dump(mode="json"),
                    "is_locked": True,
                    "is_active": True,
                    "validation_state": "PRODUCTION_READY",
                    "source_type": "BUILTIN",
                }
            )

        return results


@router.get("/source-folders")
def get_source_folders(project_id: uuid.UUID, request: Request) -> dict[str, list[str]]:
    with request.app.state.session_factory() as session:
        folders = _get_folders(session)
        return {"folders": folders}


@router.post("/source-folders")
def update_source_folders(
    project_id: uuid.UUID, payload: SourceFoldersUpdate, request: Request
) -> dict[str, list[str]]:
    with request.app.state.session_factory() as session:
        _save_folders(session, payload.folders)
        session.commit()
        return {"folders": payload.folders}


@router.post("/scan")
def scan_workflows(project_id: uuid.UUID, request: Request) -> list[dict[str, Any]]:
    with request.app.state.session_factory() as session:
        folders = _get_folders(session)
        discovered = []

        # Find registered template checksums to detect UNREGISTERED vs REGISTERED
        registered_checksums = set(
            session.scalars(
                select(WorkflowProfile.template_checksum).where(
                    WorkflowProfile.project_id == project_id,
                    WorkflowProfile.template_checksum.is_not(None),
                )
            ).all()
        )

        for folder_str in folders:
            folder_path = Path(folder_str).expanduser().resolve()
            if not folder_path.is_dir():
                continue

            loader = WorkflowTemplateLoader(folder_path)
            try:
                templates = loader.list_templates()
            except Exception:
                continue

            for workflow in templates:
                manifest_path = workflow.path.with_suffix(".manifest.json")
                manifest_obj = None
                validation_error = None
                state = "DISCOVERED — NOT PRODUCTION READY"

                # Check if we can find a matching builtin manifest or local manifest
                # Try local manifest first
                if manifest_path.is_file():
                    try:
                        manifest_obj = SemanticManifest.model_validate_json(
                            manifest_path.read_text(encoding="utf-8")
                        )
                    except Exception as exc:
                        validation_error = f"Manifest parse error: {exc}"
                        state = "INVALID"
                else:
                    # Look up by template name matching builtin manifests
                    for builtin_m in ManifestRegistry.load_builtin().all():
                        if builtin_m.template_filename == workflow.path.name:
                            manifest_obj = builtin_m
                            break

                if manifest_obj is not None and validation_error is None:
                    try:
                        validate_manifest_against_workflow(manifest_obj, workflow)
                        state = "PRODUCTION_READY"
                    except WorkflowManifestError as exc:
                        validation_error = str(exc)
                        state = "INVALID"

                # Check if already registered in database
                is_registered = workflow.sha256 in registered_checksums

                discovered.append(
                    {
                        "folder": str(folder_path),
                        "filename": workflow.path.name,
                        "checksum": workflow.sha256,
                        "validation_state": state,
                        "validation_error": validation_error,
                        "is_registered": is_registered,
                        "capabilities": manifest_obj.capabilities.model_dump(mode="json")
                        if manifest_obj
                        else None,
                        "mode": manifest_obj.workflow_mode.value if manifest_obj else None,
                    }
                )

        return discovered


@router.post("/register", status_code=201)
def register_workflow(
    project_id: uuid.UUID, payload: RegisterWorkflowPayload, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")

        # Load file
        folder_path = Path(payload.folder).expanduser().resolve()
        if not folder_path.is_dir():
            raise HTTPException(status_code=400, detail="source folder does not exist")

        loader = WorkflowTemplateLoader(folder_path)
        try:
            workflow = loader.load(payload.filename)
        except WorkflowLoadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Find manifest
        manifest_path = workflow.path.with_suffix(".manifest.json")
        manifest_obj = None
        if manifest_path.is_file():
            try:
                manifest_obj = SemanticManifest.model_validate_json(
                    manifest_path.read_text(encoding="utf-8")
                )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"manifest error: {exc}") from exc
        else:
            # Built-in lookup
            for builtin_m in ManifestRegistry.load_builtin().all():
                if builtin_m.template_filename == workflow.path.name:
                    manifest_obj = builtin_m
                    break

        if manifest_obj is None:
            raise HTTPException(
                status_code=422, detail="cannot register a workflow without a semantic manifest"
            )

        # Validate
        try:
            validate_manifest_against_workflow(manifest_obj, workflow)
        except WorkflowManifestError as exc:
            raise HTTPException(
                status_code=422, detail=f"semantic validation failed: {exc}"
            ) from exc

        # Check uniqueness of (key, version) in project
        existing = session.scalar(
            select(WorkflowProfile)
            .where(WorkflowProfile.project_id == project_id, WorkflowProfile.key == payload.key)
            .limit(1)
        )
        if existing is not None:
            raise HTTPException(
                status_code=409, detail=f"workflow profile with key {payload.key} already exists"
            )

        # Insert
        profile = WorkflowProfile(
            project_id=project_id,
            key=payload.key,
            display_name=payload.display_name,
            backend_key="comfyui",
            mode=manifest_obj.workflow_mode,
            version=1,
            template_path=workflow.path.as_posix(),
            manifest_path=manifest_path.as_posix()
            if manifest_path.is_file()
            else f"builtin:{manifest_obj.profile_key}",
            template_checksum=workflow.sha256,
            capabilities_json=manifest_obj.capabilities.model_dump(mode="json"),
            required_models_json=list(manifest_obj.capabilities.required_models),
            runtime_config_json={
                "video_context": manifest_obj.defaults.video_context,
                "audio_context": manifest_obj.defaults.audio_context,
            },
            is_active=True,
            is_locked=False,  # Unlocked since user imported it
        )
        session.add(profile)
        session.commit()

        return {
            "id": str(profile.id),
            "key": profile.key,
            "display_name": profile.display_name,
            "version": profile.version,
            "template_checksum": profile.template_checksum,
            "is_active": profile.is_active,
        }


@router.get("/sets")
def list_workflow_sets(project_id: uuid.UUID, request: Request) -> list[dict[str, Any]]:
    with request.app.state.session_factory() as session:
        # Load builtin sets
        builtin_sets = WorkflowSetRegistry.load_builtin().all()
        results = []

        for b in builtin_sets:
            results.append(
                {
                    "key": b.key,
                    "display_name": b.display_name,
                    "description": b.description,
                    "validation_state": b.validation_state,
                    "roles": {role.value: profile_key for role, profile_key in b.roles.items()},
                    "source_type": "BUILTIN",
                }
            )

        # Load database sets
        db_sets = session.scalars(
            select(WorkflowSet).where(WorkflowSet.is_archived.is_(False))
        ).all()

        for d in db_sets:
            results.append(
                {
                    "key": d.key,
                    "display_name": d.display_name,
                    "description": d.description,
                    "validation_state": d.validation_state,
                    "roles": {
                        "START": d.start_profile_key,
                        "CONTINUE": d.continue_profile_key,
                        "SPEAKER_FIX": d.speaker_fix_profile_key,
                    },
                    "source_type": "CUSTOM",
                }
            )

        return results


@router.post("/sets", status_code=201)
def create_workflow_set(
    project_id: uuid.UUID, payload: WorkflowSetPayload, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        # Check uniqueness in DB and Builtin
        builtin_keys = {b.key for b in WorkflowSetRegistry.load_builtin().all()}
        if payload.key in builtin_keys:
            raise HTTPException(
                status_code=409, detail=f"Workflow set key {payload.key} matches a built-in set"
            )

        existing = session.scalar(select(WorkflowSet).where(WorkflowSet.key == payload.key))
        if existing is not None:
            raise HTTPException(
                status_code=409, detail=f"Workflow set with key {payload.key} already exists"
            )

        # Validate role profiles and modes
        start_mode = _get_profile_mode(session, payload.start_profile_key)
        if start_mode != WorkflowMode.START:
            raise HTTPException(
                status_code=422,
                detail=f"START role requires a START mode workflow. Profile {payload.start_profile_key} mode is {start_mode}",
            )

        continue_mode = _get_profile_mode(session, payload.continue_profile_key)
        if continue_mode != WorkflowMode.CONTINUE:
            raise HTTPException(
                status_code=422,
                detail=f"CONTINUE role requires a CONTINUE mode workflow. Profile {payload.continue_profile_key} mode is {continue_mode}",
            )

        speaker_fix_mode = _get_profile_mode(session, payload.speaker_fix_profile_key)
        if speaker_fix_mode != WorkflowMode.CONTINUE:
            raise HTTPException(
                status_code=422,
                detail=f"SPEAKER_FIX role requires a CONTINUE mode workflow. Profile {payload.speaker_fix_profile_key} mode is {speaker_fix_mode}",
            )

        db_set = WorkflowSet(
            key=payload.key,
            display_name=payload.display_name,
            description=payload.description,
            start_profile_key=payload.start_profile_key,
            continue_profile_key=payload.continue_profile_key,
            speaker_fix_profile_key=payload.speaker_fix_profile_key,
            validation_state="PRODUCTION_READY",
        )
        session.add(db_set)
        session.commit()

        return {
            "key": db_set.key,
            "display_name": db_set.display_name,
            "validation_state": db_set.validation_state,
        }


@router.patch("/sets/{key}")
def patch_workflow_set(
    project_id: uuid.UUID, key: str, payload: WorkflowSetPatchPayload, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        db_set = session.scalar(select(WorkflowSet).where(WorkflowSet.key == key))
        if db_set is None:
            raise HTTPException(status_code=404, detail="custom workflow set does not exist")

        if payload.display_name is not None:
            db_set.display_name = payload.display_name
        if payload.description is not None:
            db_set.description = payload.description

        start_profile = payload.start_profile_key or db_set.start_profile_key
        continue_profile = payload.continue_profile_key or db_set.continue_profile_key
        speaker_fix_profile = payload.speaker_fix_profile_key or db_set.speaker_fix_profile_key

        if payload.start_profile_key is not None:
            mode = _get_profile_mode(session, start_profile)
            if mode != WorkflowMode.START:
                raise HTTPException(
                    status_code=422,
                    detail=f"START role requires a START mode workflow. Mode: {mode}",
                )
            db_set.start_profile_key = start_profile

        if payload.continue_profile_key is not None:
            mode = _get_profile_mode(session, continue_profile)
            if mode != WorkflowMode.CONTINUE:
                raise HTTPException(
                    status_code=422,
                    detail=f"CONTINUE role requires a CONTINUE mode workflow. Mode: {mode}",
                )
            db_set.continue_profile_key = continue_profile

        if payload.speaker_fix_profile_key is not None:
            mode = _get_profile_mode(session, speaker_fix_profile)
            if mode != WorkflowMode.CONTINUE:
                raise HTTPException(
                    status_code=422,
                    detail=f"SPEAKER_FIX role requires a CONTINUE mode workflow. Mode: {mode}",
                )
            db_set.speaker_fix_profile_key = speaker_fix_profile

        session.commit()
        return {
            "key": db_set.key,
            "display_name": db_set.display_name,
            "validation_state": db_set.validation_state,
        }


@router.post("/sets/{key}/archive")
def archive_workflow_set(project_id: uuid.UUID, key: str, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        db_set = session.scalar(select(WorkflowSet).where(WorkflowSet.key == key))
        if db_set is None:
            raise HTTPException(status_code=404, detail="custom workflow set does not exist")

        db_set.is_active = False
        db_set.is_archived = True
        session.commit()
        return {"key": key, "is_archived": True}


@router.post("/sets/{key}/validate")
def validate_workflow_set(project_id: uuid.UUID, key: str, request: Request) -> dict[str, Any]:
    """Re-check a custom set's registered role compatibility before use."""
    with request.app.state.session_factory() as session:
        db_set = session.scalar(select(WorkflowSet).where(WorkflowSet.key == key))
        if db_set is None:
            raise HTTPException(status_code=404, detail="custom workflow set does not exist")
        required = (
            ("START", db_set.start_profile_key, WorkflowMode.START),
            ("CONTINUE", db_set.continue_profile_key, WorkflowMode.CONTINUE),
            ("SPEAKER_FIX", db_set.speaker_fix_profile_key, WorkflowMode.CONTINUE),
        )
        for role, profile_key, expected in required:
            if _get_profile_mode(session, profile_key) != expected:
                db_set.validation_state = "INVALID"
                session.commit()
                raise HTTPException(
                    status_code=422, detail=f"{role} profile is not compatible: {profile_key}"
                )
        db_set.validation_state = "PRODUCTION_READY"
        session.commit()
        return {"key": key, "validation_state": db_set.validation_state}


@router.delete("/sets/{key}")
def delete_workflow_set(project_id: uuid.UUID, key: str, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        db_set = session.scalar(select(WorkflowSet).where(WorkflowSet.key == key))
        if db_set is None:
            raise HTTPException(status_code=404, detail="custom workflow set does not exist")

        # Dependency check
        # A. Project Default
        project = session.get(Project, project_id)
        if (
            project
            and project.settings_json
            and project.settings_json.get("workflow_set_key") == key
        ):
            raise HTTPException(
                status_code=409,
                detail="Workflow set is currently used as the Project default; change the default first.",
            )

        # B. Episode settings
        episodes_using = session.scalars(
            select(Episode).where(Episode.project_id == project_id)
        ).all()
        for ep in episodes_using:
            if ep.settings_json and ep.settings_json.get("workflow_set_key") == key:
                raise HTTPException(
                    status_code=409,
                    detail=f"Workflow set is used as an override in Episode '{ep.title}'",
                )

        # C. Candidate history snapshots
        candidates = session.scalars(select(Candidate)).all()
        for cand in candidates:
            if cand.clip.episode.project_id == project_id:
                # check workflow_set_key directly, or search inside metadata
                if cand.workflow_set_key == key:
                    raise HTTPException(
                        status_code=409,
                        detail="Workflow set is historically referenced in production Candidates; archive it instead.",
                    )
                snapshot = cand.workflow_snapshot_json or {}
                meta = snapshot.get("metadata", {}) if isinstance(snapshot, dict) else {}
                if isinstance(meta, dict) and meta.get("workflow_set_key") == key:
                    raise HTTPException(
                        status_code=409,
                        detail="Workflow set is historically referenced in Candidate metadata snapshots; archive it instead.",
                    )

        session.delete(db_set)
        session.commit()
        return {"key": key, "deleted": True}
