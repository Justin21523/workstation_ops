from __future__ import annotations

import re
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.audit_log import record_operator_audit
from h3_studio.db.models import Act, Episode, Project, Reference
from h3_studio.domain.enums import ProductionStatus
from h3_studio.domain.settings import (
    EffectiveProductionSettings,
    resolve_effective_settings,
    validate_production_settings,
)
from h3_studio.production.workflow_selection import DEFAULT_PRODUCTION_WORKFLOW_SET_KEY
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry, SemanticManifest
from h3_studio.workflows.projection import WorkflowProjection, project_workflow
from h3_studio.workflows.registry import (
    WorkflowSetRegistry,
    canonical_workflow_set_key,
    ensure_builtin_workflow_profiles,
)

router = APIRouter(prefix="/studio", tags=["studio"])


class ProjectCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    settings: dict[str, Any] = Field(default_factory=dict)

    @staticmethod
    def _validate(values: dict[str, Any]) -> dict[str, Any]:
        return validate_production_settings(values)

    _settings_valid = field_validator("settings")(_validate)


class ProjectUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    settings: dict[str, Any] | None = None
    settings_patch: dict[str, Any] | None = None
    settings_clear: tuple[str, ...] = ()
    expected_updated_at: datetime | None = None

    _settings_valid = field_validator("settings", "settings_patch")(
        lambda value: None if value is None else validate_production_settings(value)
    )


class EpisodeCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    episode_number: int | None = Field(default=None, ge=1)
    title: str = Field(min_length=1, max_length=240)
    # Runtime is deliberately required at the API boundary.  The ORM keeps
    # its legacy 600-second fallback for older internal fixtures, but a new
    # production Episode must never silently inherit an ambiguous duration.
    target_runtime_sec: int = Field(gt=0)
    bible: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)

    _settings_valid = field_validator("settings")(lambda value: validate_production_settings(value))


class EpisodeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    episode_number: int | None = Field(default=None, ge=1)
    target_runtime_sec: int | None = Field(default=None, gt=0)
    bible: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    settings_patch: dict[str, Any] | None = None
    settings_clear: tuple[str, ...] = ()
    expected_updated_at: datetime | None = None

    _settings_valid = field_validator("settings", "settings_patch")(
        lambda value: None if value is None else validate_production_settings(value)
    )


class StudioProjectResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    settings: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class StudioEpisodeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    id: uuid.UUID
    project_id: uuid.UUID
    episode_number: int
    title: str
    target_runtime_sec: int
    production_status: ProductionStatus
    bible: dict[str, Any]
    settings: dict[str, Any]
    current_clip_id: uuid.UUID | None
    last_canonical_clip_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None


class ReadinessItem(BaseModel):
    key: str
    status: Literal["PASS", "WARNING", "BLOCKING", "PARTIAL"]
    message: str
    action: str


class EpisodeReadinessResponse(BaseModel):
    episode_id: uuid.UUID
    items: tuple[ReadinessItem, ...]
    ready: bool


class ProductionPresetResponse(BaseModel):
    id: str
    display_name: str
    description: str
    settings: dict[str, Any]


class WorkflowSetResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    display_name: str
    description: str
    validation_state: str
    roles: dict[str, str]


class ProductionConfigResponse(BaseModel):
    """Authoritative project/episode production configuration read model.

    Concrete role projections are deliberately returned by the backend.  The
    frontend must not reconstruct WorkflowSet precedence or semantic controls.
    """

    model_config = ConfigDict(frozen=True)

    workflow_set: WorkflowSetResponse | None
    workflow_set_source: Literal["APPLICATION_DEFAULT", "PROJECT", "EPISODE", "LEGACY", "UNSET"]
    role_projections: dict[str, WorkflowProjection]
    warnings: tuple[str, ...]


class ProductionOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    settings_patch: dict[str, Any] = Field(default_factory=dict)
    settings_clear: tuple[str, ...] = ()
    expected_updated_at: datetime | None = None


class EpisodeProductionConfigResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    episode: StudioEpisodeResponse
    effective_settings: EffectiveProductionSettings
    workflow_set: WorkflowSetResponse | None
    workflow_set_source: Literal["APPLICATION_DEFAULT", "PROJECT", "EPISODE", "LEGACY", "UNSET"]
    role_projections: dict[str, WorkflowProjection]
    warnings: tuple[str, ...]


class ProjectProductionOverrideResponse(ProductionConfigResponse):
    project: StudioProjectResponse


class EpisodeProductionOverrideResponse(EpisodeProductionConfigResponse):
    pass


_PRODUCTION_PRESETS = (
    ProductionPresetResponse(
        id="h3-long-form-16gb",
        display_name="H3 Long-form · 16GB",
        description="Validated defaults for a 16GB GPU long-form H3 workflow.",
        settings={
            "resolution": "736x416",
            "fps": 24,
            "audio_sample_rate": 32000,
            "workflow_set_key": "h3_longform_ref2va_fullref_voicelock_16gb",
            "seed_policy": "deterministic",
            "clip_duration_sec": 5,
        },
    ),
)


def _factory(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.session_factory)


def _slug(value: str) -> str:
    result = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return result or "h3-project"


def _touch(entity: Project | Episode) -> None:
    # SQLite's CURRENT_TIMESTAMP has one-second precision; optimistic
    # concurrency needs a value that changes for two saves in one second.
    entity.updated_at = datetime.now(UTC).replace(tzinfo=None)


def _project_response(project: Project) -> StudioProjectResponse:
    return StudioProjectResponse(
        id=project.id,
        name=project.name,
        slug=project.slug,
        description=project.description,
        settings=dict(project.settings_json or {}),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _episode_response(episode: Episode) -> StudioEpisodeResponse:
    return StudioEpisodeResponse(
        id=episode.id,
        project_id=episode.project_id,
        episode_number=episode.episode_number,
        title=episode.title,
        target_runtime_sec=episode.target_runtime_sec,
        production_status=episode.production_status,
        bible=dict(episode.bible_json or {}),
        settings=dict(episode.settings_json or {}),
        current_clip_id=episode.current_clip_id,
        last_canonical_clip_id=episode.last_canonical_clip_id,
        created_at=episode.created_at,
        updated_at=episode.updated_at,
        archived_at=episode.archived_at,
    )


def _workflow_set_response(item: Any) -> WorkflowSetResponse:
    return WorkflowSetResponse(
        key=item.key,
        display_name=item.display_name,
        description=item.description,
        validation_state=item.validation_state,
        roles={role.value: profile_key for role, profile_key in item.roles.items()},
    )


def _semantic_overrides(settings: dict[str, Any], manifest: SemanticManifest) -> dict[str, Any]:
    """Pass only genuinely supported manifest controls to the projection.

    Stored legacy generation defaults such as resolution/fps are intentionally
    not projected as runtime overrides while their injector remains PARTIAL.
    This prevents the UI from presenting persistence as proven ComfyUI
    consumption.
    """

    supported = {
        control.key
        for control in manifest.controls
        if control.state == "SUPPORTED" and control.overrideable
    }
    return {
        key: settings[key] for key in supported if key in settings and settings[key] is not None
    }


def _production_config(
    project: Project,
    request: Request,
    *,
    episode: Episode | None = None,
    session: Session,
) -> ProductionConfigResponse | EpisodeProductionConfigResponse:
    manifests = ManifestRegistry.load_builtin()
    sets = WorkflowSetRegistry.load_builtin(manifests)
    project_settings = dict(project.settings_json or {})
    episode_settings = dict(episode.settings_json or {}) if episode else {}
    raw_set = episode_settings.get("workflow_set_key") if episode else None
    source: Literal["APPLICATION_DEFAULT", "PROJECT", "EPISODE", "LEGACY", "UNSET"] = "UNSET"
    if raw_set is None:
        raw_set = project_settings.get("workflow_set_key")
        source = "PROJECT" if raw_set else "UNSET"
    else:
        source = "EPISODE"
    if raw_set is None:
        legacy = episode_settings.get("workflow_profile") if episode else None
        if legacy is None:
            legacy = project_settings.get("workflow_profile")
        raw_set = legacy
        source = "LEGACY" if legacy else "UNSET"
    if raw_set is None:
        raw_set = DEFAULT_PRODUCTION_WORKFLOW_SET_KEY
        source = "APPLICATION_DEFAULT"
    set_key = canonical_workflow_set_key(
        str(raw_set) if raw_set is not None else None,
        sets=sets,
        manifests=manifests,
    )
    warnings: list[str] = []
    definition = None
    if set_key is None:
        if raw_set:
            warnings.append("Selected workflow set is not production validated.")
    else:
        definition = sets.get(set_key)
        if definition.validation_state != "PRODUCTION_VALIDATED":
            warnings.append("Selected workflow set is not production validated.")
    loader = WorkflowTemplateLoader(request.app.state.settings.resolved_workflow_template_root)
    projections: dict[str, WorkflowProjection] = {}
    if definition is not None and definition.validation_state == "PRODUCTION_VALIDATED":
        for role, profile_key in definition.roles.items():
            manifest = manifests.get(profile_key)
            projections[role.value] = project_workflow(
                manifest,
                loader,
                project_overrides=_semantic_overrides(project_settings, manifest),
                episode_overrides=_semantic_overrides(episode_settings, manifest),
            )
    response_kwargs = {
        "workflow_set": _workflow_set_response(definition) if definition else None,
        "workflow_set_source": source,
        "role_projections": projections,
        "warnings": tuple(warnings),
    }
    if episode is None:
        return ProductionConfigResponse(**response_kwargs)
    profiles = ensure_builtin_workflow_profiles(session, project)
    effective = resolve_effective_settings(project, episode, profiles)
    return EpisodeProductionConfigResponse(
        episode=_episode_response(episode),
        effective_settings=effective,
        **response_kwargs,
    )


_B2_PROTECTED_SETTINGS = frozenset(
    {"seed", "output_prefix", "latent_index", "latent_chain", "canonical_source"}
)
_B2_PARTIAL_GENERATION_SETTINGS = frozenset(
    {"resolution", "clip_duration_sec", "fps", "audio_sample_rate", "turbo_enabled"}
)


def _validate_b2_override(patch: dict[str, Any], clear: tuple[str, ...] = ()) -> None:
    validate_production_settings(patch)
    if _B2_PROTECTED_SETTINGS.intersection(patch):
        raise HTTPException(
            status_code=422,
            detail="Protected and runtime-derived production values cannot be overridden.",
        )
    partial = _B2_PARTIAL_GENERATION_SETTINGS.intersection(patch)
    if partial:
        names = ", ".join(sorted(partial))
        raise HTTPException(
            status_code=422,
            detail=f"Production override is not yet supported for: {names}.",
        )
    if "workflow_set_key" in patch:
        sets = WorkflowSetRegistry.load_builtin()
        key = patch["workflow_set_key"]
        if not isinstance(key, str) or canonical_workflow_set_key(key, sets=sets) is None:
            raise HTTPException(
                status_code=422,
                detail="Workflow Set is not a production-validated registry entry.",
            )
    if "workflow_profile" in patch:
        raise HTTPException(
            status_code=422,
            detail="Select a Workflow Set; individual workflow roles are resolved per Candidate.",
        )
    if set(clear).intersection(_B2_PROTECTED_SETTINGS | _B2_PARTIAL_GENERATION_SETTINGS):
        raise HTTPException(
            status_code=422,
            detail="Protected or PARTIAL production values cannot be reset through this endpoint.",
        )


@router.get(
    "/projects/{project_id}/production-config",
    response_model=ProductionConfigResponse,
)
def project_production_config(project_id: uuid.UUID, request: Request) -> ProductionConfigResponse:
    with _factory(request)() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        return cast(ProductionConfigResponse, _production_config(project, request, session=session))


@router.get(
    "/episodes/{episode_id}/production-config",
    response_model=EpisodeProductionConfigResponse,
)
def episode_production_config(
    episode_id: uuid.UUID, request: Request
) -> EpisodeProductionConfigResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        project = session.get(Project, episode.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        return cast(
            EpisodeProductionConfigResponse,
            _production_config(project, request, episode=episode, session=session),
        )


@router.patch(
    "/projects/{project_id}/production-overrides",
    response_model=ProjectProductionOverrideResponse,
)
def update_project_production_overrides(
    project_id: uuid.UUID,
    payload: ProductionOverrideRequest,
    request: Request,
) -> ProjectProductionOverrideResponse:
    with _factory(request)() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        if payload.expected_updated_at and project.updated_at != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail="project changed; reload before saving")
        _validate_b2_override(payload.settings_patch, payload.settings_clear)
        settings = dict(project.settings_json or {})
        settings.update(payload.settings_patch)
        for key in payload.settings_clear:
            settings.pop(key, None)
        project.settings_json = validate_production_settings(settings)
        _touch(project)
        record_operator_audit(
            session,
            action="project_production_override",
            source="STUDIO",
            actor_id=None,
            resource_type="project",
            resource_id=str(project.id),
            outcome="SUCCEEDED",
            detail={
                "settings_patch": payload.settings_patch,
                "settings_clear": payload.settings_clear,
            },
        )
        session.commit()
        session.refresh(project)
        config = cast(
            ProductionConfigResponse,
            _production_config(project, request, session=session),
        )
        return ProjectProductionOverrideResponse(
            project=_project_response(project), **config.model_dump()
        )


@router.patch(
    "/episodes/{episode_id}/production-overrides",
    response_model=EpisodeProductionOverrideResponse,
)
def update_episode_production_overrides(
    episode_id: uuid.UUID,
    payload: ProductionOverrideRequest,
    request: Request,
) -> EpisodeProductionOverrideResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        project = session.get(Project, episode.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        if payload.expected_updated_at and episode.updated_at != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail="episode changed; reload before saving")
        _validate_b2_override(payload.settings_patch, payload.settings_clear)
        settings = dict(episode.settings_json or {})
        settings.update(payload.settings_patch)
        for key in payload.settings_clear:
            settings.pop(key, None)
        episode.settings_json = validate_production_settings(settings)
        _touch(episode)
        record_operator_audit(
            session,
            action="episode_production_override",
            source="STUDIO",
            actor_id=None,
            resource_type="episode",
            resource_id=str(episode.id),
            outcome="SUCCEEDED",
            detail={
                "settings_patch": payload.settings_patch,
                "settings_clear": payload.settings_clear,
            },
        )
        session.commit()
        session.refresh(episode)
        config = cast(
            EpisodeProductionConfigResponse,
            _production_config(project, request, episode=episode, session=session),
        )
        return EpisodeProductionOverrideResponse(**config.model_dump())


@router.post("/projects", response_model=StudioProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreateRequest, request: Request) -> StudioProjectResponse:
    with _factory(request)() as session:
        # T2-H0B: every NEW Project is provisioned with an explicit,
        # immutable storage_namespace at creation time, so it gets real
        # structural canonical/candidate storage isolation automatically --
        # no caller ever needs to remember a manual project_root/
        # storage_overrides override for isolation to hold. The id is
        # generated here (rather than left to the ORM column default) so
        # the namespace can be derived from it before the row is flushed.
        project_id = uuid.uuid4()
        project = Project(
            id=project_id,
            name=payload.name.strip(),
            slug=_slug(payload.slug or payload.name),
            description=payload.description,
            settings_json={**payload.settings, "storage_namespace": str(project_id)},
        )
        session.add(project)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail="project slug already exists") from exc
        session.refresh(project)
        return _project_response(project)


@router.patch("/projects/{project_id}", response_model=StudioProjectResponse)
def update_project(
    project_id: uuid.UUID, payload: ProjectUpdateRequest, request: Request
) -> StudioProjectResponse:
    with _factory(request)() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        if payload.expected_updated_at and project.updated_at != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail="project changed; reload before saving")
        if payload.name is not None:
            project.name = payload.name.strip()
        if "description" in payload.model_fields_set:
            project.description = payload.description
        if payload.settings is not None:
            project.settings_json = payload.settings
        if payload.settings_patch or payload.settings_clear:
            settings = dict(project.settings_json or {})
            settings.update(payload.settings_patch or {})
            for key in payload.settings_clear:
                settings.pop(key, None)
            project.settings_json = validate_production_settings(settings)
        record_operator_audit(
            session,
            action="project_revision",
            source="STUDIO",
            actor_id=None,
            resource_type="project",
            resource_id=str(project.id),
            outcome="SUCCEEDED",
            detail={
                "revision_type": "project_settings",
                "snapshot": {
                    "name": project.name,
                    "description": project.description,
                    "settings": dict(project.settings_json or {}),
                },
            },
        )
        _touch(project)
        session.commit()
        session.refresh(project)
        return _project_response(project)


@router.post(
    "/projects/{project_id}/episodes",
    response_model=StudioEpisodeResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_episode(
    project_id: uuid.UUID, payload: EpisodeCreateRequest, request: Request
) -> StudioEpisodeResponse:
    with _factory(request)() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        bible = dict(payload.bible or {})
        bible["title"] = payload.title.strip()
        bible["target_runtime_sec"] = payload.target_runtime_sec
        requested_number = payload.episode_number
        if requested_number is None:
            highest_number = session.scalar(
                select(func.max(Episode.episode_number)).where(Episode.project_id == project.id)
            )
            requested_number = (highest_number or 0) + 1
        episode = Episode(
            project_id=project.id,
            episode_number=requested_number,
            title=payload.title.strip(),
            target_runtime_sec=payload.target_runtime_sec,
            bible_json=bible,
            settings_json={"automation_mode": "AUTO", **payload.settings},
            production_status=ProductionStatus.IDLE,
        )

        session.add(episode)
        try:
            session.commit()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "EPISODE_NUMBER_CONFLICT",
                    "message": f"Episode {requested_number} already exists in this Project.",
                },
            ) from exc
        session.refresh(episode)
        return _episode_response(episode)


@router.get("/episodes/{episode_id}", response_model=StudioEpisodeResponse)
def get_episode(episode_id: uuid.UUID, request: Request) -> StudioEpisodeResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        return _episode_response(episode)


@router.get("/presets", response_model=tuple[ProductionPresetResponse, ...])
def list_production_presets() -> tuple[ProductionPresetResponse, ...]:
    return _PRODUCTION_PRESETS


@router.get("/workflow-sets", response_model=tuple[WorkflowSetResponse, ...])
def list_workflow_sets() -> tuple[WorkflowSetResponse, ...]:
    """List application-owned production-valid workflow families."""

    return tuple(
        WorkflowSetResponse(
            key=item.key,
            display_name=item.display_name,
            description=item.description,
            validation_state=item.validation_state,
            roles={role.value: profile_key for role, profile_key in item.roles.items()},
        )
        for item in WorkflowSetRegistry.load_builtin().all()
    )


@router.get("/episodes/{episode_id}/readiness", response_model=EpisodeReadinessResponse)
def episode_readiness(episode_id: uuid.UUID, request: Request) -> EpisodeReadinessResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        project = session.get(Project, episode.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        profiles = ensure_builtin_workflow_profiles(session, project)
        effective = resolve_effective_settings(project, episode, profiles)
        values = {item.key: item for item in effective.values}
        profile_ok = effective.workflow_set_key is not None and not effective.warnings
        locked_references = (
            session.scalar(
                select(func.count(Reference.id)).where(
                    Reference.project_id == project.id,
                    Reference.is_locked.is_(True),
                    Reference.is_active.is_(True),
                )
            )
            or 0
        )
        act_count = (
            session.scalar(
                select(func.count(Act.id)).where(
                    Act.episode_id == episode.id,
                    Act.archived_at.is_(None),
                )
            )
            or 0
        )
        items = (
            ReadinessItem(
                key="episode_runtime",
                status="PASS" if episode.target_runtime_sec > 0 else "BLOCKING",
                message=f"Episode runtime {episode.target_runtime_sec} sec",
                action="episode-settings",
            ),
            ReadinessItem(
                key="generation_defaults",
                status=(
                    "BLOCKING"
                    if not all(
                        values[key].value is not None
                        for key in ("resolution", "fps", "audio_sample_rate")
                    )
                    else "PARTIAL"
                ),
                message=(
                    "Resolution, FPS and audio sample rate are configured, but some "
                    "runtime overrides remain PARTIAL."
                ),
                action="episode-settings",
            ),
            ReadinessItem(
                key="workflow_set",
                status="PASS" if profile_ok else "BLOCKING",
                message=(
                    f"Workflow set resolved: {effective.workflow_set_key}."
                    if profile_ok
                    else (
                        effective.warnings[0]
                        if effective.warnings
                        else "Workflow Set is unresolved."
                    )
                ),
                action="workflow-set",
            ),
            ReadinessItem(
                key="references",
                status="PASS" if locked_references else "BLOCKING",
                message=f"{locked_references} active locked reference(s) available.",
                action="references",
            ),
            ReadinessItem(
                key="story_structure",
                status="PASS" if act_count else "WARNING",
                message=(
                    f"{act_count} story act(s) planned."
                    if act_count
                    else "No story structure planned yet."
                ),
                action="story",
            ),
        )
        return EpisodeReadinessResponse(
            episode_id=episode.id,
            items=items,
            ready=all(item.status != "BLOCKING" for item in items),
        )


@router.patch("/episodes/{episode_id}", response_model=StudioEpisodeResponse)
def update_episode(
    episode_id: uuid.UUID, payload: EpisodeUpdateRequest, request: Request
) -> StudioEpisodeResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        if payload.expected_updated_at and episode.updated_at != payload.expected_updated_at:
            raise HTTPException(status_code=409, detail="episode changed; reload before saving")
        if payload.episode_number is not None and payload.episode_number != episode.episode_number:
            duplicate = session.scalar(
                select(Episode.id).where(
                    Episode.project_id == episode.project_id,
                    Episode.episode_number == payload.episode_number,
                    Episode.id != episode.id,
                )
            )
            if duplicate is not None:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "EPISODE_NUMBER_CONFLICT",
                        "message": f"Episode {payload.episode_number} already exists in this Project.",
                    },
                )
            episode.episode_number = payload.episode_number
        if payload.bible is not None:
            episode.bible_json = payload.bible
        if payload.title is not None:
            episode.title = payload.title.strip()
            if isinstance(episode.bible_json, dict):
                episode.bible_json["title"] = episode.title
        elif isinstance(episode.bible_json, dict) and "title" in episode.bible_json:
            episode.title = str(episode.bible_json["title"]).strip() or episode.title

        if payload.target_runtime_sec is not None:
            episode.target_runtime_sec = payload.target_runtime_sec
            if isinstance(episode.bible_json, dict):
                episode.bible_json["target_runtime_sec"] = episode.target_runtime_sec
        elif isinstance(episode.bible_json, dict) and "target_runtime_sec" in episode.bible_json:
            with suppress(ValueError, TypeError):
                episode.target_runtime_sec = int(episode.bible_json["target_runtime_sec"])
        if payload.settings is not None:
            episode.settings_json = payload.settings
        if payload.settings_patch or payload.settings_clear:
            settings = dict(episode.settings_json or {})
            settings.update(payload.settings_patch or {})
            for key in payload.settings_clear:
                settings.pop(key, None)
            episode.settings_json = validate_production_settings(settings)

        record_operator_audit(
            session,
            action="episode_revision",
            source="STUDIO",
            actor_id=None,
            resource_type="episode",
            resource_id=str(episode.id),
            outcome="SUCCEEDED",
            detail={
                "revision_type": "episode_authoring",
                "snapshot": {
                    "title": episode.title,
                    "target_runtime_sec": episode.target_runtime_sec,
                    "bible": dict(episode.bible_json or {}),
                    "settings": dict(episode.settings_json or {}),
                },
            },
        )
        _touch(episode)
        session.commit()
        session.refresh(episode)
        return _episode_response(episode)


def _episode_has_production_history(episode: Episode) -> bool:
    return bool(
        episode.clips
        or episode.last_canonical_clip_id
        or episode.current_clip_id
        or episode.canonical_story_state_json
        or episode.production_status
        in {
            ProductionStatus.QUEUED,
            ProductionStatus.GENERATING,
            ProductionStatus.RENDER_COMPLETE,
            ProductionStatus.REVIEW_PENDING,
            ProductionStatus.APPROVING,
            ProductionStatus.REJECTED,
            ProductionStatus.RETRYING,
            ProductionStatus.PAUSED,
            ProductionStatus.ERROR,
            ProductionStatus.COMPLETE,
        }
    )


@router.post("/episodes/{episode_id}/archive")
def archive_episode(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        episode.archived_at = datetime.now(UTC)
        episode.archived_by = request.headers.get("x-h3-actor-id") or "desktop-operator"
        _touch(episode)
        session.commit()
        return {"id": str(episode.id), "archived_at": episode.archived_at.isoformat()}


@router.post("/episodes/{episode_id}/restore")
def restore_episode(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        episode.archived_at = None
        episode.archived_by = None
        _touch(episode)
        session.commit()
        return {"id": str(episode.id), "archived_at": None}


@router.delete("/episodes/{episode_id}")
def delete_episode(episode_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        if _episode_has_production_history(episode):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "EPISODE_DELETE_BLOCKED",
                    "message": "This Episode has production history and can only be archived.",
                    "action": "ARCHIVE_EPISODE",
                },
            )
        session.delete(episode)
        session.commit()
        return {"id": str(episode_id), "deleted": True}


@router.get(
    "/episodes/{episode_id}/effective-settings",
    response_model=EffectiveProductionSettings,
)
def get_effective_settings(episode_id: uuid.UUID, request: Request) -> EffectiveProductionSettings:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        project = session.get(Project, episode.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project does not exist")
        profiles = ensure_builtin_workflow_profiles(session, project)
        return resolve_effective_settings(project, episode, profiles)
