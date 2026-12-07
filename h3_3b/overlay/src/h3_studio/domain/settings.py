from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from h3_studio.db.models import Episode, Project, WorkflowProfile
from h3_studio.production.workflow_selection import (
    WorkflowSelectionError,
    resolve_effective_workflow_set,
)
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import canonical_profile_key

KNOWN_PRODUCTION_SETTING_KEYS = frozenset(
    {
        "language",
        "visual_style",
        "workflow_profile",
        "workflow_set_key",
        "clip_duration_sec",
        "resolution",
        "fps",
        "audio_sample_rate",
        "seed_policy",
        "video_context",
        "audio_context",
        "ref_image_size",
        "narrative_style",
        "tone_guidance",
        "dialogue_guidance",
        "camera_guidance",
        "audio_guidance",
        "global_creative_notes",
        "default_reference_preset_id",
        "retry_policy",
        "automation_mode",
    }
)


class ProductionSettings(BaseModel):
    """The incremental typed contract for settings already consumed by production.

    ``extra=allow`` is intentional: older settings_json keys remain round-trip
    compatible until their consumers receive a typed contract.
    """

    model_config = ConfigDict(extra="allow")

    language: str | None = Field(default=None, min_length=1, max_length=32)
    visual_style: str | None = Field(default=None, max_length=4000)
    workflow_profile: str | None = Field(default=None, max_length=160)
    workflow_set_key: str | None = Field(default=None, max_length=160)
    clip_duration_sec: float | None = Field(default=None, gt=0, le=3600)
    resolution: str | None = None
    fps: float | None = Field(default=None, gt=0, le=240)
    audio_sample_rate: int | None = Field(default=None, ge=8000, le=384000)
    seed_policy: Literal["deterministic", "random", "fixed"] | None = None
    video_context: int | None = Field(default=None, ge=0)
    audio_context: int | None = Field(default=None, ge=0)
    ref_image_size: Literal["match", "max"] | None = None
    narrative_style: str | None = Field(default=None, max_length=4000)
    tone_guidance: str | None = Field(default=None, max_length=4000)
    dialogue_guidance: str | None = Field(default=None, max_length=4000)
    camera_guidance: str | None = Field(default=None, max_length=4000)
    audio_guidance: str | None = Field(default=None, max_length=4000)
    global_creative_notes: str | None = Field(default=None, max_length=4000)
    default_reference_preset_id: str | None = Field(default=None, max_length=160)
    retry_policy: str | None = Field(default=None, max_length=160)
    automation_mode: Literal["MANUAL", "ASSISTED", "SEMI_AUTOMATIC", "AUTO", "PAUSED"] | None = None

    @field_validator("resolution")
    @classmethod
    def valid_resolution(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[1-9][0-9]{1,4}x[1-9][0-9]{1,4}", value):
            raise ValueError("resolution must use WIDTHxHEIGHT format")
        return value


def validate_production_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Validate known keys and return the original mapping unchanged."""
    ProductionSettings.model_validate(
        {key: value for key, value in settings.items() if key in KNOWN_PRODUCTION_SETTING_KEYS}
    )
    return settings


class EffectiveSettingValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    value: Any
    source: Literal["APPLICATION_DEFAULT", "PROJECT", "EPISODE", "WORKFLOW_PROFILE", "UNSET"]
    state: Literal["VALUE", "NA", "MISSING", "UNRESOLVED"] = "VALUE"
    overridden: bool
    overrideable: bool = True


class EffectiveProductionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_id: str
    project_id: str
    values: tuple[EffectiveSettingValue, ...]
    workflow_profile_id: str | None = None
    workflow_profile_key: str | None = None
    workflow_profile_version: int | None = None
    workflow_set_key: str | None = None
    workflow_set_display_name: str | None = None
    workflow_set_source: str | None = None
    warnings: tuple[str, ...] = ()


_APPLICATION_DEFAULTS: dict[str, Any] = {
    "language": "en",
    "visual_style": None,
    "workflow_profile": None,
    "workflow_set_key": None,
    "clip_duration_sec": 5,
    "resolution": "736x416",
    "fps": 24,
    "audio_sample_rate": 32000,
    "seed_policy": "deterministic",
    "video_context": None,
    "audio_context": None,
    "ref_image_size": "match",
    "narrative_style": None,
    "tone_guidance": None,
    "dialogue_guidance": None,
    "camera_guidance": None,
    "audio_guidance": None,
    "global_creative_notes": None,
    "default_reference_preset_id": None,
    "retry_policy": "exponential",
    "automation_mode": "AUTO",
}


def resolve_effective_settings(
    project: Project, episode: Episode, profiles: tuple[WorkflowProfile, ...] = ()
) -> EffectiveProductionSettings:
    project_settings = dict(project.settings_json or {})
    episode_settings = dict(episode.settings_json or {})
    registry = ManifestRegistry.load_builtin()
    profile_key = episode_settings.get("workflow_profile") or project_settings.get(
        "workflow_profile"
    )
    resolved_profile_key = canonical_profile_key(
        str(profile_key) if profile_key else None, registry
    )
    profile = next(
        (item for item in profiles if item.is_active and item.key == resolved_profile_key), None
    )
    manifest = None
    warnings: list[str] = []
    workflow_set = None
    workflow_set_source = None
    try:
        workflow_set, workflow_set_source = resolve_effective_workflow_set(project, episode)
    except WorkflowSelectionError as exc:
        warnings.append(str(exc))

    if profile_key and workflow_set is None:
        try:
            if resolved_profile_key is None:
                raise KeyError(str(profile_key))
            manifest = registry.get(resolved_profile_key)
        except Exception:
            warnings.append(f"Workflow profile '{profile_key}' is not available.")
    elif workflow_set is None and profile_key is None:
        warnings.append("No workflow set is selected for this episode.")

    values: list[EffectiveSettingValue] = []
    for key, application_value in _APPLICATION_DEFAULTS.items():
        value: Any
        source: Literal["APPLICATION_DEFAULT", "PROJECT", "EPISODE", "WORKFLOW_PROFILE", "UNSET"]
        setting_state: Literal["VALUE", "NA", "MISSING", "UNRESOLVED"]
        if key == "workflow_set_key":
            value = workflow_set.key if workflow_set else None
            source = (
                "EPISODE"
                if workflow_set_source and workflow_set_source.startswith("EPISODE")
                else "PROJECT"
                if workflow_set_source and workflow_set_source.startswith("PROJECT")
                else "APPLICATION_DEFAULT"
                if workflow_set_source == "APPLICATION_DEFAULT"
                else "UNSET"
            )
        elif key == "workflow_profile" and workflow_set is not None:
            # A workflow family is selected here.  A concrete profile is resolved
            # per Candidate role, never conceptually defaulted to CONTINUE.
            value, source = None, "UNSET"
        elif key in episode_settings:
            value, source = episode_settings[key], "EPISODE"
        elif key in project_settings:
            value, source = project_settings[key], "PROJECT"
        else:
            manifest_value = None
            if manifest is not None and key == "video_context":
                manifest_value = manifest.defaults.video_context
            elif manifest is not None and key == "audio_context":
                manifest_value = manifest.defaults.audio_context
            if manifest_value is not None:
                value, source = manifest_value, "WORKFLOW_PROFILE"
            else:
                value, source = application_value, "APPLICATION_DEFAULT"
        if key == "workflow_profile" and resolved_profile_key is not None and workflow_set is None:
            value = resolved_profile_key
        if key == "workflow_profile" and workflow_set is not None:
            setting_state = "NA"
        elif key in {"video_context", "audio_context"}:
            if workflow_set is not None:
                if manifest is not None:
                    setting_state = "VALUE" if value is not None else "NA"
                else:
                    setting_state = "UNRESOLVED"
            elif manifest is not None and value is None:
                setting_state = "NA"
            elif manifest is not None:
                setting_state = "VALUE"
            elif profile_key:
                setting_state = "UNRESOLVED"
            else:
                setting_state = "MISSING"

        else:
            setting_state = "VALUE" if value is not None else "MISSING"
        values.append(
            EffectiveSettingValue(
                key=key,
                value=value,
                source=source,
                state=setting_state,
                overridden=source == "EPISODE",
            )
        )

    values.insert(
        0,
        EffectiveSettingValue(
            key="target_runtime_sec",
            value=episode.target_runtime_sec,
            source="EPISODE",
            overridden=True,
            overrideable=False,
            state="VALUE",
        ),
    )
    return EffectiveProductionSettings(
        episode_id=str(episode.id),
        project_id=str(project.id),
        values=tuple(values),
        workflow_profile_id=str(profile.id) if profile and workflow_set is None else None,
        workflow_profile_key=(str(profile.key) if profile and workflow_set is None else None),
        workflow_profile_version=profile.version if profile and workflow_set is None else None,
        workflow_set_key=workflow_set.key if workflow_set else None,
        workflow_set_display_name=workflow_set.display_name if workflow_set else None,
        workflow_set_source=workflow_set_source,
        warnings=tuple(warnings),
    )
