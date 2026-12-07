from __future__ import annotations

from typing import Any, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from h3_studio.audit_log import record_operator_audit
from h3_studio.db.models import ApplicationSettings
from h3_studio.integrations.runtime.gpu_topology import normalize_bdf

router = APIRouter(prefix="/settings", tags=["application-settings"])

DEFAULTS: dict[str, Any] = {
    "automation_mode": "AUTO",
    "default_language": "en",
    "notifications_enabled": True,
    "poll_interval_sec": 10,
    "preferred_workflow_set": "h3_longform_ref2va_fullref_voicelock_16gb",
    "reference_image_sizing": "MATCH_WORKFLOW",
    "safe_retry_policy": "ASK_OPERATOR",
    "auto_prepare_next": False,
    "auto_submit_after_prepare": False,
    "pause_on_render_failure": True,
    "max_automatic_retries": 0,
    "retry_backoff_sec": 10,
    "unload_llm_before_render": True,
    "reload_llm_after_render": False,
    "max_simultaneous_render_jobs": 1,
    "llm_timeout_sec": 120,
    "llm_max_retries": 2,
    "llm_startup_timeout_sec": 120,
    "llm_health_poll_interval_sec": 2,
    "llm_residency_policy": "AUTO",
    "comfyui_timeout_sec": 30,
    "default_resolution": "736x416",
    "default_fps": 24,
    "default_clip_duration_sec": 5,
    "default_audio_sample_rate": 32000,
    "default_seed_policy": "RANDOM",
    "llm_profiles": [],
    "comfyui_profiles": [],
    "default_llm_profile_id": None,
    "default_comfyui_profile_id": None,
    "runtime_policy": {
        "release_llm_before_render": True,
        "reload_llm_after_render": False,
        "keep_comfyui_available": True,
        "release_gpu_when_paused": True,
        "idle_llm_unload_timeout_sec": 300,
        "transition_timeout_sec": 120,
        "max_transition_retries": 1,
        "min_free_vram_warning_mb": 1024,
        "max_simultaneous_render_jobs": 1,
        "pause_on_transition_failure": True,
    },
    "notification_preferences": {
        "render_started": False,
        "render_completed": True,
        "render_failed": True,
        "review_pending": True,
        "candidate_approved": True,
        "candidate_rejected": True,
        "episode_paused": True,
        "resource_failure": True,
        "episode_completed": True,
    },
    "discord_preferences": {
        "enabled": False,
        "guild_id": None,
        "channel_id": None,
        "publish_render_completed": True,
        "publish_failures": True,
        "publish_review_pending": True,
        "publish_approval_activity": False,
        "publish_rejection_activity": False,
        "publish_episode_completed": True,
        "reconnect": True,
    },
}


class ApplicationSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    automation_mode: str | None = Field(default=None)
    default_language: str | None = Field(default=None, max_length=20)
    notifications_enabled: bool | None = None
    poll_interval_sec: int | None = Field(default=None, ge=2, le=300)
    preferred_workflow_set: str | None = Field(default=None, max_length=160)
    reference_image_sizing: str | None = Field(default=None, max_length=40)
    safe_retry_policy: str | None = Field(default=None, max_length=40)
    auto_prepare_next: bool | None = None
    auto_submit_after_prepare: bool | None = None
    pause_on_render_failure: bool | None = None
    max_automatic_retries: int | None = Field(default=None, ge=0, le=10)
    retry_backoff_sec: int | None = Field(default=None, ge=0, le=3600)
    unload_llm_before_render: bool | None = None
    reload_llm_after_render: bool | None = None
    max_simultaneous_render_jobs: int | None = Field(default=None, ge=1, le=1)
    llm_timeout_sec: int | None = Field(default=None, ge=5, le=3600)
    llm_max_retries: int | None = Field(default=None, ge=0, le=10)
    comfyui_timeout_sec: int | None = Field(default=None, ge=5, le=3600)
    default_resolution: str | None = Field(default=None, pattern=r"^\d+x\d+$")
    default_fps: int | None = Field(default=None, ge=1, le=120)
    default_clip_duration_sec: int | None = Field(default=None, ge=1, le=60)
    default_audio_sample_rate: int | None = Field(default=None, ge=8000, le=192000)
    default_seed_policy: str | None = Field(default=None, pattern="^(RANDOM|FIXED|INCREMENT)$")


class RuntimeProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    ownership: str = Field(default="EXTERNAL", pattern="^(EXTERNAL|APP_MANAGED)$")
    endpoint: str = Field(min_length=1, max_length=300)
    model_id: str | None = Field(default=None, max_length=300)
    timeout_sec: int = Field(default=120, ge=5, le=3600)
    request_timeout_sec: int | None = Field(default=None, ge=5, le=3600)
    startup_timeout_sec: int | None = Field(default=None, ge=5, le=3600)
    health_poll_interval_sec: float | None = Field(default=None, gt=0, le=60)
    residency_policy: str = Field(
        default="AUTO",
        pattern="^(AUTO|UNLOAD_AFTER_PLANNING|KEEP_LOADED_UNTIL_RENDER|KEEP_LOADED_BETWEEN_PLANNING_TASKS)$",
    )
    retry_count: int = Field(default=2, ge=0, le=10)
    context_size: int | None = Field(default=None, ge=1, le=1_000_000)
    threads: int | None = Field(default=None, ge=1, le=512)
    gpu_layers: int | None = Field(default=None, ge=0, le=1024)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    max_tokens: int | None = Field(default=None, ge=1, le=60000)
    health_timeout_sec: int | None = Field(default=None, ge=1, le=300)
    batch_size: int | None = Field(default=None, ge=1, le=65536)
    ubatch_size: int | None = Field(default=None, ge=1, le=65536)
    cpu_moe: int | None = Field(default=None, ge=0, le=1024)
    flash_attention: bool | None = None
    kv_cache_k: str | None = Field(default=None, max_length=40)
    kv_cache_v: str | None = Field(default=None, max_length=40)
    unified_kv: bool | None = None
    context_shift: bool | None = None
    parallel_slots: int | None = Field(default=None, ge=1, le=128)
    chat_template: str | None = Field(default=None, max_length=120)
    structured_output: str | None = Field(default=None, max_length=80)
    reasoning_mode: str | None = Field(default=None, max_length=80)
    top_k: int | None = Field(default=None, ge=0, le=1000)
    min_p: float | None = Field(default=None, ge=0, le=1)
    repeat_penalty: float | None = Field(default=None, ge=0, le=4)
    cache_reuse: int | None = Field(default=None, ge=0, le=8192)
    seed_policy: str | None = Field(default=None, max_length=40)
    websocket_url: str | None = Field(default=None, max_length=300)
    render_timeout_sec: int | None = Field(default=None, ge=5, le=86400)
    polling_interval_sec: int | None = Field(default=None, ge=1, le=300)
    reconnect_policy: str | None = Field(default=None, max_length=40)
    input_root: str | None = Field(default=None, max_length=500)
    output_root: str | None = Field(default=None, max_length=500)
    workflow_source_roots: list[str] = Field(default_factory=list, max_length=20)
    # Physical device this runtime owns, as a PCI BDF (e.g. 0000:05:00.0), never a
    # GPU index. When an EXTERNAL LLM profile and the ComfyUI profile declare
    # DIFFERENT devices they are independent owners (no cross-device handoff).
    gpu_bdf: str | None = Field(default=None, max_length=20)

    @field_validator("gpu_bdf")
    @classmethod
    def _normalize_gpu_bdf(cls, value: str | None) -> str | None:
        return normalize_bdf(value)


class RuntimePolicyPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release_llm_before_render: bool | None = None
    reload_llm_after_render: bool | None = None
    keep_comfyui_available: bool | None = None
    release_gpu_when_paused: bool | None = None
    idle_llm_unload_timeout_sec: int | None = Field(default=None, ge=0, le=86400)
    transition_timeout_sec: int | None = Field(default=None, ge=5, le=3600)
    max_transition_retries: int | None = Field(default=None, ge=0, le=10)
    min_free_vram_warning_mb: int | None = Field(default=None, ge=0, le=1_000_000)
    max_simultaneous_render_jobs: int | None = Field(default=None, ge=1, le=1)
    pause_on_transition_failure: bool | None = None


class NotificationPreferencesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    render_started: bool | None = None
    render_completed: bool | None = None
    render_failed: bool | None = None
    review_pending: bool | None = None
    candidate_approved: bool | None = None
    candidate_rejected: bool | None = None
    episode_paused: bool | None = None
    resource_failure: bool | None = None
    episode_completed: bool | None = None


class DiscordPreferencesPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    guild_id: str | None = Field(default=None, max_length=120)
    channel_id: str | None = Field(default=None, max_length=120)
    publish_render_completed: bool | None = None
    publish_failures: bool | None = None
    publish_review_pending: bool | None = None
    publish_approval_activity: bool | None = None
    publish_rejection_activity: bool | None = None
    publish_episode_completed: bool | None = None
    reconnect: bool | None = None


def _record(session: Any) -> ApplicationSettings:
    row = cast(
        ApplicationSettings | None,
        session.scalar(
            select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
        ),
    )
    if row is None:
        row = ApplicationSettings(scope_key="default", settings_json=dict(DEFAULTS))
        session.add(row)
        session.flush()
    merged = {**DEFAULTS, **dict(row.settings_json or {})}
    row.settings_json = merged
    return row


def _payload(row: ApplicationSettings) -> dict[str, Any]:
    return {"id": str(row.id), "scope_key": row.scope_key, "settings": dict(row.settings_json)}


@router.get("")
def get_application_settings(request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        row = _record(session)
        session.commit()
        return _payload(row)


@router.patch("")
def patch_application_settings(
    payload: ApplicationSettingsPatch, request: Request
) -> dict[str, Any]:
    if payload.automation_mode not in {None, "MANUAL", "ASSISTED", "SEMI_AUTOMATIC", "AUTO", "PAUSED"}:
        raise HTTPException(
            status_code=422,
            detail="Automation mode must be MANUAL, ASSISTED, SEMI_AUTOMATIC, AUTO or PAUSED.",
        )
    if payload.reference_image_sizing not in {None, "MATCH_WORKFLOW", "PROJECT_DEFAULT"}:
        raise HTTPException(
            status_code=422,
            detail="Choose a supported reference image sizing policy.",
        )
    with request.app.state.session_factory() as session:
        row = _record(session)
        changes = payload.model_dump(exclude_unset=True, exclude_none=True)
        row.settings_json = {**dict(row.settings_json), **changes}
        # RuntimeService receives the process-level settings object. Apply only
        # the safe centralized client policies immediately; external ownership
        # and executable/model paths remain read-only.
        process_settings = request.app.state.settings
        for key in ("llm_timeout_sec", "llm_max_retries", "comfyui_timeout_sec"):
            if key in changes:
                setattr(process_settings, key, changes[key])
        record_operator_audit(
            session,
            action="application_settings_update",
            source=request.headers.get("x-h3-source", "DESKTOP"),
            actor_id=request.headers.get("x-h3-actor-id"),
            resource_type="application_settings",
            resource_id=str(row.id),
            outcome="SUCCEEDED",
            detail={"changed_keys": sorted(changes)},
        )
        session.commit()
        return _payload(row)


def _nested_update(row: ApplicationSettings, key: str, value: dict[str, Any]) -> None:
    current = dict(row.settings_json or {})
    current[key] = {**dict(current.get(key) or {}), **value}
    row.settings_json = current


def _profiles(row: ApplicationSettings, key: str) -> list[dict[str, Any]]:
    raw = row.settings_json.get(key, []) if isinstance(row.settings_json, dict) else []
    return [item for item in raw if isinstance(item, dict) and item.get("id")]


@router.get("/control-center")
async def get_settings_control_center(request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        row = _record(session)
        llm_profiles = _profiles(row, "llm_profiles")
        if not llm_profiles:
            # Make the safe built-in H3 profile visible and editable through
            # the same application-owned profile authority as custom profiles.
            builtin = dict(request.app.state.runtime_service.get_active_llm_profile())
            llm_profiles = [builtin]
            data = dict(row.settings_json)
            data["llm_profiles"] = llm_profiles
            data["default_llm_profile_id"] = builtin["id"]
            row.settings_json = data
        session.commit()
        settings = dict(row.settings_json)
        application_payload = _payload(row)
    runtime = await request.app.state.runtime_service.status()
    process = request.app.state.settings
    active_llm_profile = request.app.state.runtime_service.get_active_llm_profile()
    return {
        "application": application_payload,
        "runtime_policy": settings.get("runtime_policy", {}),
        "llm_profiles": llm_profiles,
        "comfyui_profiles": _profiles(row, "comfyui_profiles"),
        "defaults": {
            "llm_profile_id": settings.get("default_llm_profile_id"),
            "comfyui_profile_id": settings.get("default_comfyui_profile_id"),
        },
        "services": {
            "llm": {
                "status": "ONLINE" if runtime.llm_available else "OFFLINE",
                "ownership": runtime.llm_ownership,
                "endpoint": active_llm_profile.get("endpoint", process.llm_base_url),
                "model_id": active_llm_profile.get("model_id", process.llm_model_id),
                "controls": [],
            },
            "comfyui": {
                "status": "ONLINE" if runtime.comfyui_available else "OFFLINE",
                "ownership": "EXTERNAL",
                "endpoint": process.comfyui_base_url,
                "controls": [],
            },
        },
        "resources": {
            "runtime": runtime.__dict__
            if hasattr(runtime, "__dict__")
            else {
                "mode": runtime.mode.value,
                "switching": runtime.switching,
                "active_resource": runtime.active_resource,
                "gpu": runtime.gpu,
            }
        },
        "notifications": settings.get("notification_preferences", {}),
        "discord": {
            **dict(settings.get("discord_preferences") or {}),
            "token_configured": bool(
                process.discord_bot_token or process.notification_action_secret
            )
            and bool(process.discord_bot_token),
            "status": "CONFIGURED" if process.discord_bot_token else "NOT_CONFIGURED",
        },
        "storage": {
            "project_root": str(process.resolved_project_root),
            "candidate_videos": str(process.resolved_candidate_video_root),
            "canonical_videos": str(process.resolved_canonical_video_root),
            "candidate_latents": str(process.resolved_candidate_latent_root),
            "canonical_latents": str(process.resolved_canonical_latent_root),
            "ffmpeg": str(process.ffmpeg_path),
        },
    }


@router.post("/llm-profiles")
def create_llm_profile(payload: RuntimeProfileRequest, request: Request) -> dict[str, Any]:
    return _create_profile(payload, request, "llm_profiles", "default_llm_profile_id")


@router.post("/comfyui-profiles")
def create_comfyui_profile(payload: RuntimeProfileRequest, request: Request) -> dict[str, Any]:
    return _create_profile(payload, request, "comfyui_profiles", "default_comfyui_profile_id")


@router.patch("/{profile_type}-profiles/{profile_id}")
def update_runtime_profile(
    profile_type: str, profile_id: UUID, payload: RuntimeProfileRequest, request: Request
) -> dict[str, Any]:
    key = {"llm": "llm_profiles", "comfyui": "comfyui_profiles"}.get(profile_type)
    if key is None:
        raise HTTPException(status_code=404, detail="unknown runtime profile type")
    with request.app.state.session_factory() as session:
        row = _record(session)
        profiles = _profiles(row, key)
        for index, item in enumerate(profiles):
            if item.get("id") == str(profile_id):
                updated = {"id": str(profile_id), **payload.model_dump()}
                profiles[index] = updated
                data = dict(row.settings_json)
                data[key] = profiles
                row.settings_json = data
                session.commit()
                return updated
        raise HTTPException(status_code=404, detail="profile does not exist")


def _create_profile(
    payload: RuntimeProfileRequest, request: Request, key: str, default_key: str
) -> dict[str, Any]:
    item = {"id": str(uuid4()), **payload.model_dump()}
    with request.app.state.session_factory() as session:
        row = _record(session)
        current = _profiles(row, key)
        current.append(item)
        data = dict(row.settings_json)
        data[key] = current
        row.settings_json = data
        session.commit()
    return item


@router.patch("/runtime-policy")
def patch_runtime_policy(payload: RuntimePolicyPatch, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        row = _record(session)
        _nested_update(
            row,
            "runtime_policy",
            payload.model_dump(exclude_unset=True, exclude_none=True),
        )
        session.commit()
        return dict(row.settings_json["runtime_policy"])


@router.patch("/notifications")
def patch_notification_preferences(
    payload: NotificationPreferencesPatch, request: Request
) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        row = _record(session)
        _nested_update(
            row,
            "notification_preferences",
            payload.model_dump(exclude_unset=True, exclude_none=True),
        )
        session.commit()
        return dict(row.settings_json["notification_preferences"])


@router.patch("/discord")
def patch_discord_preferences(payload: DiscordPreferencesPatch, request: Request) -> dict[str, Any]:
    with request.app.state.session_factory() as session:
        row = _record(session)
        _nested_update(
            row,
            "discord_preferences",
            payload.model_dump(exclude_unset=True, exclude_none=True),
        )
        session.commit()
        return dict(row.settings_json["discord_preferences"])


@router.post("/{profile_type}-profiles/{profile_id}/set-default")
def set_profile_default(profile_type: str, profile_id: UUID, request: Request) -> dict[str, Any]:
    key = {"llm": "llm_profiles", "comfyui": "comfyui_profiles"}.get(profile_type)
    default_key = {
        "llm": "default_llm_profile_id",
        "comfyui": "default_comfyui_profile_id",
    }.get(profile_type)
    if key is None or default_key is None:
        raise HTTPException(status_code=404, detail="unknown runtime profile type")
    with request.app.state.session_factory() as session:
        row = _record(session)
        if not any(item.get("id") == str(profile_id) for item in _profiles(row, key)):
            raise HTTPException(status_code=404, detail="profile does not exist")
        data = dict(row.settings_json)
        data[default_key] = str(profile_id)
        row.settings_json = data
        selected = next(item for item in _profiles(row, key) if item.get("id") == str(profile_id))
        process_settings = request.app.state.settings
        if profile_type == "llm":
            process_settings.llm_base_url = selected["endpoint"]
            if selected.get("model_id"):
                process_settings.llm_model_id = selected["model_id"]
            process_settings.llm_timeout_sec = selected.get(
                "timeout_sec", process_settings.llm_timeout_sec
            )
            process_settings.llm_max_retries = selected.get(
                "retry_count", process_settings.llm_max_retries
            )
            for field in ("temperature", "top_p", "max_tokens"):
                if selected.get(field) is not None:
                    setattr(process_settings, f"llm_{field}", selected[field])
        else:
            process_settings.comfyui_base_url = selected["endpoint"]
            process_settings.comfyui_timeout_sec = selected.get(
                "timeout_sec", process_settings.comfyui_timeout_sec
            )
        session.commit()
        return {"profile_id": str(profile_id), "default": True}


@router.delete("/{profile_type}-profiles/{profile_id}")
def delete_runtime_profile(profile_type: str, profile_id: UUID, request: Request) -> dict[str, Any]:
    key = {"llm": "llm_profiles", "comfyui": "comfyui_profiles"}.get(profile_type)
    default_key = {
        "llm": "default_llm_profile_id",
        "comfyui": "default_comfyui_profile_id",
    }.get(profile_type)
    if key is None or default_key is None:
        raise HTTPException(status_code=404, detail="unknown runtime profile type")
    with request.app.state.session_factory() as session:
        row = _record(session)
        if row.settings_json.get(default_key) == str(profile_id):
            raise HTTPException(status_code=409, detail="default profile must be changed first")
        data = dict(row.settings_json)
        before = _profiles(row, key)
        data[key] = [item for item in before if item.get("id") != str(profile_id)]
        if len(data[key]) == len(before):
            raise HTTPException(status_code=404, detail="profile does not exist")
        row.settings_json = data
        session.commit()
        return {"id": str(profile_id), "deleted": True}
