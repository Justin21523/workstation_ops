from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from importlib.resources import files

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Project, WorkflowProfile
from h3_studio.domain.enums import WorkflowRole
from h3_studio.workflows.manifest import ManifestRegistry, SemanticManifest

# Display names were used by the first Project/Episode editors.  They remain
# accepted as input, but stable profile keys are the only authoritative value
# used by workflow resolution and candidate generation.
BUILTIN_PROFILE_DISPLAY_NAMES: dict[str, str] = {
    "h3_start_voicelock": "START — Full Reference VoiceLock",
    "h3_continue_voicelock_22_22": "CONTINUE — FullRef VoiceLock 22/22",
    "h3_continue_voicelock_22_5": "CONTINUE — Speaker Fix 22/5",
    "h3_empty_fl2va_i2v": "EMPTY — FL2VA I2V Plate (16GB)",
}

LEGACY_PROFILE_ALIASES: dict[str, str] = {
    "START — Full Reference VoiceLock": "h3_start_voicelock",
    "START - Full Reference VoiceLock": "h3_start_voicelock",
    "H3 START Voice Lock": "h3_start_voicelock",
    "CONTINUE — FullRef VoiceLock 22/22": "h3_continue_voicelock_22_22",
    "CONTINUE - FullRef VoiceLock 22/22": "h3_continue_voicelock_22_22",
    "H3 CONTINUE Voice Lock 22/22": "h3_continue_voicelock_22_22",
    "Continue 22/22": "h3_continue_voicelock_22_22",
    "CONTINUE — FullRef VoiceLock 22/5": "h3_continue_voicelock_22_5",
    "CONTINUE - FullRef VoiceLock 22/5": "h3_continue_voicelock_22_5",
    "H3 CONTINUE Voice Lock 22/5": "h3_continue_voicelock_22_5",
    "Speaker Fix 22/5": "h3_continue_voicelock_22_5",
}


class WorkflowSetDefinition(BaseModel):
    """A production workflow family owned by the application registry.

    Projects reference this stable key in settings_json.  Concrete profiles
    remain project-scoped database rows because existing Candidate and
    ReferenceBinding records already depend on those immutable identities.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = Field(ge=1)
    key: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    display_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    validation_state: str = Field(min_length=1)
    roles: dict[WorkflowRole, str]

    @field_validator("roles")
    @classmethod
    def require_roles(cls, value: dict[WorkflowRole, str]) -> dict[WorkflowRole, str]:
        required = {WorkflowRole.START, WorkflowRole.CONTINUE, WorkflowRole.SPEAKER_FIX}
        if required.difference(value):
            raise ValueError("workflow set is missing a required role")
        if any(not profile_key.strip() for profile_key in value.values()):
            raise ValueError("workflow set role profile keys must not be blank")
        return value


class WorkflowSetRegistry:
    """Loads declarative production workflow families from package resources."""

    def __init__(self, definitions: dict[str, WorkflowSetDefinition]) -> None:
        self._definitions = definitions

    @classmethod
    def load_builtin(cls, manifests: ManifestRegistry | None = None) -> WorkflowSetRegistry:
        active_manifests = manifests or ManifestRegistry.load_builtin()
        root = files("h3_studio.resources.workflow_sets")
        definitions: dict[str, WorkflowSetDefinition] = {}
        available_profiles = {manifest.profile_key for manifest in active_manifests.all()}
        for resource in sorted(root.iterdir(), key=lambda item: item.name):
            if not resource.name.endswith(".json"):
                continue
            try:
                definition = WorkflowSetDefinition.model_validate_json(
                    resource.read_text(encoding="utf-8")
                )
            except (ValueError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid workflow set definition: {resource.name}") from exc
            missing = set(definition.roles.values()).difference(available_profiles)
            if missing:
                raise ValueError(
                    f"workflow set {definition.key} references unknown profiles: "
                    f"{', '.join(sorted(missing))}"
                )
            if definition.key in definitions:
                raise ValueError(f"duplicate workflow set key: {definition.key}")
            definitions[definition.key] = definition
        if not definitions:
            raise ValueError("no workflow set definitions are available")
        return cls(definitions)

    def all(self) -> tuple[WorkflowSetDefinition, ...]:
        return tuple(self._definitions[key] for key in sorted(self._definitions))

    def get(self, key: str) -> WorkflowSetDefinition:
        try:
            return self._definitions[key]
        except KeyError as exc:
            raise ValueError(f"unknown workflow set: {key}") from exc

    def set_for_profile(self, profile_key: str) -> WorkflowSetDefinition | None:
        matches = [
            definition
            for definition in self._definitions.values()
            if profile_key in definition.roles.values()
        ]
        if len(matches) > 1:
            raise ValueError(f"profile belongs to multiple workflow sets: {profile_key}")
        return matches[0] if matches else None


def canonical_profile_key(
    value: str | None, registry: ManifestRegistry | None = None
) -> str | None:
    """Return a built-in stable key for a stable key or known legacy label."""

    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    active_registry = registry or ManifestRegistry.load_builtin()
    if candidate in {manifest.profile_key for manifest in active_registry.all()}:
        return candidate
    return LEGACY_PROFILE_ALIASES.get(candidate)


def canonical_workflow_set_key(
    value: str | None,
    *,
    sets: WorkflowSetRegistry | None = None,
    manifests: ManifestRegistry | None = None,
) -> str | None:
    """Resolve a stable set key, or migrate a legacy profile value lazily."""

    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    active_sets = sets or WorkflowSetRegistry.load_builtin(manifests)
    if candidate in {definition.key for definition in active_sets.all()}:
        return candidate
    profile_key = canonical_profile_key(candidate, manifests)
    if profile_key is None:
        return None
    definition = active_sets.set_for_profile(profile_key)
    return definition.key if definition else None


def _profile_from_manifest(project_id: uuid.UUID, manifest: SemanticManifest) -> WorkflowProfile:
    return WorkflowProfile(
        project_id=project_id,
        key=manifest.profile_key,
        display_name=BUILTIN_PROFILE_DISPLAY_NAMES.get(manifest.profile_key, manifest.profile_key),
        backend_key="comfyui",
        mode=manifest.workflow_mode,
        version=1,
        template_path=manifest.template_filename,
        manifest_path=f"builtin:{manifest.profile_key}",
        capabilities_json=manifest.capabilities.model_dump(mode="json"),
        required_models_json=list(manifest.capabilities.required_models),
        runtime_config_json={
            "video_context": manifest.defaults.video_context,
            "audio_context": manifest.defaults.audio_context,
        },
        is_active=True,
        is_locked=True,
    )


def ensure_builtin_workflow_profiles(
    session: Session, project: Project, registry: ManifestRegistry | None = None
) -> tuple[WorkflowProfile, ...]:
    """Materialize built-in profiles for a project without replacing custom rows.

    This is intentionally idempotent and additive.  Existing user-created or
    legacy display-name rows are preserved; new production requests use the
    stable built-in keys.
    """

    active_registry = registry or ManifestRegistry.load_builtin()
    workflow_sets = WorkflowSetRegistry.load_builtin(active_registry)
    production_profile_keys = {
        profile_key
        for definition in workflow_sets.all()
        if definition.validation_state == "PRODUCTION_VALIDATED"
        for profile_key in definition.roles.values()
    }
    existing = {
        (item.key, item.version): item
        for item in session.scalars(
            select(WorkflowProfile).where(WorkflowProfile.project_id == project.id)
        ).all()
    }
    changed = False
    for manifest in active_registry.all():
        if manifest.profile_key not in production_profile_keys:
            continue
        identity = (manifest.profile_key, 1)
        if identity not in existing:
            profile = _profile_from_manifest(project.id, manifest)
            session.add(profile)
            existing[identity] = profile
            changed = True
    if changed:
        session.commit()
    return tuple(
        item
        for item in session.scalars(
            select(WorkflowProfile)
            .where(
                WorkflowProfile.project_id == project.id,
                WorkflowProfile.is_active.is_(True),
                WorkflowProfile.key.in_(production_profile_keys),
            )
            .order_by(WorkflowProfile.key, WorkflowProfile.version)
        ).all()
    )


def ensure_empty_fl2va_profile(
    session: Session, project: Project, registry: ManifestRegistry | None = None
) -> WorkflowProfile:
    """Materialize the FL2VA I2V empty-scene workflow profile for ``project`` if absent."""
    profile = session.scalar(
        select(WorkflowProfile).where(
            WorkflowProfile.project_id == project.id,
            WorkflowProfile.key == "h3_empty_fl2va_i2v",
            WorkflowProfile.version == 1,
        )
    )
    if profile is not None:
        return profile
    manifest = (registry or ManifestRegistry.load_builtin()).get("h3_empty_fl2va_i2v")
    profile = _profile_from_manifest(project.id, manifest)
    session.add(profile)
    session.commit()
    return profile


def builtin_profile_summaries(
    registry: ManifestRegistry | None = None,
) -> Iterable[SemanticManifest]:
    return (registry or ManifestRegistry.load_builtin()).all()
