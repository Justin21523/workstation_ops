# backend/src/h3_studio/core/config.py
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from h3_studio.versioning import product_version


class AppSettings(BaseSettings):
    """Process-level settings. Project/episode overrides remain database data."""

    model_config = SettingsConfigDict(
        env_prefix="H3_STUDIO_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    app_name: str = "H3 Production Studio"
    app_version: str = Field(default_factory=product_version)
    environment: Literal["development", "test", "production"] = "development"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_allowed_origins: tuple[str, ...] = (
        "http://127.0.0.1:5173",
        "http://tauri.localhost",
        "tauri://localhost",
    )
    project_root: Path = Path("var/dev-project")
    database_filename: str = "project.db"
    # r5-v3.1 prompt compiler: Episodes opt in; the global default stays "off".
    prompt_compiler: Literal["off", "v3"] = "off"
    ffprobe_path: Path = Path("/usr/bin/ffprobe")
    # padding kept around the measured speech when assembly trims a speaking-turn Clip
    assembly_speech_pre_sec: float = Field(default=0.15, ge=0, le=2)
    assembly_speech_post_sec: float = Field(default=0.35, ge=0, le=2)
    assembly_turn_gap_sec: float = Field(default=0.25, ge=0.05, le=1)   # silence between two different speakers
    database_url: str | None = None
    comfyui_base_url: str = "http://127.0.0.1:8188"
    comfyui_timeout_sec: float = Field(default=30.0, gt=0, le=3600)
    render_worker_enabled: bool = False
    # LF2-R4T-F14-C1: shadow-only runtime-first Beat pacing evaluation,
    # computed in parallel with (never instead of) the live
    # BeatExecutionPlan on each real planning step. Pure/read-only,
    # logged as structured evidence only -- never written to the
    # database, never read by build_planner_input_payload, never able to
    # influence a live scheduling decision. Default True since it carries
    # zero live-behavior risk by construction; settable to False purely to
    # produce the C1 zero-live-effect enabled/disabled comparison test.
    shadow_runtime_pacing_enabled: bool = True
    # LF2-R4T-F14-C2: promotes runtime-first Beat pacing from shadow (C1)
    # to LIVE authority (StoryExecutionAuthority.beat_plan overrides
    # exit_eligible/status/codes; static min/target/max_clip_budget become
    # backward-compatible fields/legacy diagnostics only). Operational
    # rollback flag, not dual authority -- exactly one path is live per
    # request. Default True after successful C2 promotion; set False to
    # fall back to the previously verified static/legacy authority.
    runtime_first_pacing_enabled: bool = True
    # LF2-R4T-F14-Q2P: promotes the two-stage (Stage A dialogue-mode
    # selection, then Stage B mode-specific creative generation) planner
    # over the single-stage free-choice planner, after a real-Qwen A/B
    # showed a materially higher raw Arc-mode-selection rate (100% vs
    # 16.67%) and backend Arc materialization rate (50% vs 8.3%) at zero
    # cost to safety/authority gates. Operational rollback flag, not dual
    # authority -- PlanningService.plan_active reads it once per request and
    # exactly one path is live; plan() (single-stage) and plan_two_stage()
    # both remain independently callable for comparison/rollback. Default
    # True after promotion; set False to fall back to the previously
    # verified single-stage planner.
    two_stage_dialogue_planning_enabled: bool = True
    render_worker_interval_sec: float = Field(default=2.0, gt=0, le=3600)
    render_worker_sync_limit: int = Field(default=4, ge=1, le=100)
    # ComfyUI is a shared GPU runtime.  Unload completed render models so VRAM
    # usage cannot grow across a long production episode.  The next render
    # will load only the models it needs.
    release_comfyui_memory_after_render: bool = True
    comfyui_output_root: Path = Path("/mnt/c/ai_tools/comfyui/output")
    comfyui_input_root: Path = Path("/mnt/c/ai_tools/comfyui/input")
    # PR-5A: the ComfyUI installation root (where comfy_extras/ lives), for
    # the H3 compatibility readiness check. H3-1: defaults to the ComfyUI that
    # is actually running (comfyui-next, v0.47.1); input/output stay in the
    # shared directories above. Set it to None explicitly to fall back to
    # comfyui_output_root.parent.
    comfyui_installation_root: Path | None = Path("/mnt/c/ai_tools/comfyui-next")
    candidate_video_root: Path = Path("videos/candidates")
    canonical_video_root: Path = Path("videos/canonical")
    candidate_latent_root: Path = Path("latents/candidates")
    canonical_latent_root: Path = Path("latents/canonical")
    episode_export_root: Path = Path("exports/episodes")
    workflow_template_root: Path = Path(
        "/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom"
    )
    model_root: Path = Path("/mnt/c/ai_models")
    qc_worker_enabled: bool = False
    qc_poll_interval_sec: float = Field(default=2.0, gt=0, le=3600)
    qc_inference_python: Path = Path("/home/justin/miniconda3/envs/ai_env/bin/python")
    qc_model_cache_root: Path = Path("/mnt/c/ai_models/audio/diarization/cache")
    qc_vlm_model_path: Path = Path(
        "/mnt/c/ai_models/language/llm/Qwen3.6-35B-A3B-GGUF/Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf"
    )
    qc_vlm_mmproj_path: Path = Path(
        "/mnt/c/ai_models/language/llm/Qwen3.6-35B-A3B-GGUF/mmproj-F16.gguf"
    )
    qc_syncnet_root: Path = Path("/mnt/c/ai_models/video/lipsync/SyncNet/src")
    qc_device: str = "auto"
    qc_max_retries: int = Field(default=2, ge=0, le=10)
    qc_max_concurrency: int = Field(default=1, ge=1, le=4)
    qc_require_advanced_models: bool = True
    gpu_lease_path: Path = Path("/run/lock/h3-studio-gpu.lock")
    # Dual-GPU workstation identity (PCI BDF, never a GPU index). When BOTH are
    # set and differ, the external LLM device and the render device are
    # independent owners and mode switches perform no cross-device handoff.
    # Unset (the default) keeps the historical single-shared-GPU behaviour.
    # A profile's own ``gpu_bdf`` overrides these. See
    # h3_studio.integrations.runtime.gpu_topology.
    llm_gpu_bdf: str | None = None
    comfyui_gpu_bdf: str | None = None
    llm_base_url: str = "http://127.0.0.1:8080/v1"
    llm_model_id: str = "Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf"
    llm_timeout_sec: float = Field(default=120.0, gt=0, le=3600)
    llm_max_retries: int = Field(default=2, ge=0, le=10)
    llm_temperature: float = Field(default=0.7, ge=0, le=2)
    llm_top_p: float = Field(default=0.8, gt=0, le=1)
    llm_max_tokens: int = Field(default=16384, ge=1, le=60000)
    ffmpeg_path: Path = Path("/usr/bin/ffmpeg")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    telegram_enabled: bool = False
    telegram_bot_token: str | None = None
    telegram_allowed_chat_ids: tuple[str, ...] = ()
    mobile_notifications_enabled: bool = False
    mobile_ntfy_url: str = "https://ntfy.sh"
    mobile_ntfy_topic: str | None = None
    mobile_ntfy_token: str | None = None
    discord_enabled: bool = False
    discord_application_id: str | None = None
    discord_bot_token: str | None = None
    discord_guild_id: str | None = None
    discord_channel_id: str | None = None
    discord_interaction_channel_id: str | None = None
    discord_max_upload_bytes: int = Field(default=8 * 1024 * 1024, ge=1_000_000)
    discord_allowed_user_ids: tuple[str, ...] = ()
    discord_allowed_role_ids: tuple[str, ...] = ()
    notification_action_secret: str = "change-me-in-production"

    @model_validator(mode="after")
    def validate_notification_security(self) -> AppSettings:
        if (
            self.telegram_enabled or self.discord_enabled
        ) and self.notification_action_secret == "change-me-in-production":
            raise ValueError(
                "notification_action_secret must be changed when Telegram or Discord is enabled"
            )
        return self

    @field_validator("discord_allowed_user_ids", "discord_allowed_role_ids", mode="before")
    @classmethod
    def normalize_discord_ids(cls, value: object) -> object:
        """Environment JSON may represent Discord snowflakes as numbers."""
        if isinstance(value, (list, tuple)):
            return tuple(str(item) for item in value)
        return value

    @field_validator("llm_gpu_bdf", "comfyui_gpu_bdf")
    @classmethod
    def normalize_gpu_bdf(cls, value: str | None) -> str | None:
        from h3_studio.integrations.runtime.gpu_topology import normalize_bdf

        return normalize_bdf(value)

    @field_validator("database_filename")
    @classmethod
    def validate_database_filename(cls, value: str) -> str:
        if Path(value).name != value or value in {"", ".", ".."}:
            raise ValueError("database_filename must be a plain filename")
        return value

    @field_validator(
        "candidate_video_root",
        "canonical_video_root",
        "candidate_latent_root",
        "canonical_latent_root",
    )
    @classmethod
    def validate_project_storage_root(cls, value: Path) -> Path:
        if value == Path("."):
            raise ValueError("project storage root must not be empty")
        if not value.is_absolute() and ".." in value.parts:
            raise ValueError("relative project storage root must not escape project_root")
        return value

    @field_validator("comfyui_base_url", "llm_base_url")
    @classmethod
    def strip_url_suffix(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def resolved_project_root(self) -> Path:
        return self.project_root.expanduser().resolve()

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        database_path = self.resolved_project_root / self.database_filename
        return f"sqlite:///{database_path.as_posix()}"

    @property
    def resolved_comfyui_output_root(self) -> Path:
        return self.comfyui_output_root.expanduser().resolve()

    @property
    def resolved_comfyui_installation_root(self) -> Path:
        if self.comfyui_installation_root is not None:
            return self.comfyui_installation_root.expanduser().resolve()
        return self.resolved_comfyui_output_root.parent

    @property
    def resolved_h3_compatibility_root(self) -> Path | None:
        """PR-5A.1: the root a real H3 submission should check compatibility
        against, or None to skip the check entirely.

        None only for environment == "test" -- the same established
        convention integrations/runtime/service.py already uses to
        distinguish a controlled test double from a real dependency (see
        its start_llm_process_is_real gate). Every other environment
        (development, production) always resolves a real Path here and the
        submission guard fails closed on any non-READY result -- this
        property is the ONLY place that decides whether the check applies,
        never a weakening of what a non-READY result means once checked.
        """
        if self.environment == "test":
            return None
        return self.resolved_comfyui_installation_root

    @property
    def resolved_candidate_video_root(self) -> Path:
        return self._resolve_project_storage_root(self.candidate_video_root)

    @property
    def resolved_canonical_video_root(self) -> Path:
        return self._resolve_project_storage_root(self.canonical_video_root)

    @property
    def resolved_candidate_latent_root(self) -> Path:
        return self._resolve_project_storage_root(self.candidate_latent_root)

    @property
    def resolved_canonical_latent_root(self) -> Path:
        return self._resolve_project_storage_root(self.canonical_latent_root)

    @property
    def resolved_episode_export_root(self) -> Path:
        return self._resolve_project_storage_root(self.episode_export_root)

    @property
    def resolved_workflow_template_root(self) -> Path:
        return self.workflow_template_root.expanduser().resolve()

    def _resolve_project_storage_root(self, value: Path) -> Path:
        expanded = value.expanduser()
        if expanded.is_absolute():
            return expanded.resolve()
        return (self.resolved_project_root / expanded).resolve()


@lru_cache
def get_settings() -> AppSettings:
    return AppSettings()


# T2-H0B: per-Project structural storage isolation. `canonical_video_root`/
# `canonical_latent_root` (and, in principle, the other project-scoped
# roots) are otherwise a single process-wide root shared by every Project --
# `CanonicalStorage`'s canonical filename is `clip_{clip_index:06d}{suffix}`
# with NO Project component at all, so two different Projects' Clip N would
# collide in the same directory today. `Project.settings_json` is an
# existing JSON column (no migration) that can carry an explicit, immutable
# `storage_namespace` string -- when present, storage resolution nests under
# it; when absent (every pre-existing Project that predates this fix, most
# importantly the real production Project), resolution is BYTE-IDENTICAL to
# today's shared global root, so no existing file is relocated and no
# existing Project needs a metadata write to keep working. New Projects are
# provisioned with a `storage_namespace` at creation time (see
# api/routes/studio.py's create_project) so they get real isolation
# automatically, with no manual override required from any caller.
_PROJECT_STORAGE_NAMESPACE_KEY = "storage_namespace"


def project_storage_namespace(project_settings_json: Mapping[str, Any] | None) -> str | None:
    """The Project's stored storage-isolation identity, or ``None`` for a
    pre-existing Project that has never been provisioned with one.

    Deliberately keyed by an explicit, immutable, backend-assigned string
    (set once at Project creation to ``str(project.id)`` -- never derived
    from the mutable ``name``/``slug`` fields) rather than any
    human-editable identity: renaming a Project must never relocate its
    storage.
    """

    if not project_settings_json:
        return None
    value = project_settings_json.get(_PROJECT_STORAGE_NAMESPACE_KEY)
    return str(value) if value else None


def resolve_project_storage_root(
    settings: AppSettings,
    project_settings_json: Mapping[str, Any] | None,
    *,
    key: str,
    default: Path,
) -> Path:
    """Resolve one project-scoped storage root.

    ``default`` is the settings' own already-resolved global root for
    ``key`` (e.g. ``settings.resolved_canonical_video_root``). When the
    Project carries an explicit ``storage_namespace``, the root nests one
    level below the global root under that namespace -- structurally
    non-colliding with any other namespace, including another Project's.
    When absent, returns ``default`` unchanged: this is the safe,
    non-breaking fallback for every Project that predates this fix.
    """

    namespace = project_storage_namespace(project_settings_json)
    if not namespace:
        return default
    return (default / namespace).resolve()


@dataclass(frozen=True, slots=True)
class ProjectStorageRoots:
    """Immutable, already-resolved per-Project storage authority.

    Resolved once from Project identity + settings at the production/
    service boundary, then passed downward -- callers never re-derive
    these paths from a live ORM ``Project`` object themselves.
    """

    canonical_video_root: Path
    canonical_latent_root: Path
    candidate_video_root: Path
    candidate_latent_root: Path
    episode_export_root: Path


def resolve_project_storage_roots(
    settings: AppSettings,
    project_settings_json: Mapping[str, Any] | None,
) -> ProjectStorageRoots:
    """Resolve all five project-scoped storage roots for one Project.

    ``project_settings_json=None`` (no Project resolved at all) behaves
    exactly like a Project with no ``storage_namespace``: every root
    resolves to today's shared global default, unchanged.
    """

    return ProjectStorageRoots(
        canonical_video_root=resolve_project_storage_root(
            settings, project_settings_json,
            key="canonical_video_root", default=settings.resolved_canonical_video_root,
        ),
        canonical_latent_root=resolve_project_storage_root(
            settings, project_settings_json,
            key="canonical_latent_root", default=settings.resolved_canonical_latent_root,
        ),
        candidate_video_root=resolve_project_storage_root(
            settings, project_settings_json,
            key="candidate_video_root", default=settings.resolved_candidate_video_root,
        ),
        candidate_latent_root=resolve_project_storage_root(
            settings, project_settings_json,
            key="candidate_latent_root", default=settings.resolved_candidate_latent_root,
        ),
        episode_export_root=resolve_project_storage_root(
            settings, project_settings_json,
            key="episode_export_root", default=settings.resolved_episode_export_root,
        ),
    )


def resolve_runtime_first_enabled(settings: Any) -> bool:
    """LF2-R4T-F14-Q3: the ONE place `runtime_first_pacing_enabled` is read.

    Every internal authority function that used to default
    `runtime_first_enabled: bool = True` on its own has had that silent
    default removed -- every caller must resolve the concrete value here
    (from a real `AppSettings`/`application_settings` object already in
    scope) and pass it explicitly. Raises rather than guessing when
    `settings` is missing the attribute, since a caller reaching this
    function without a real settings object is itself the rollback-coverage
    bug this exists to prevent.
    """
    if not hasattr(settings, "runtime_first_pacing_enabled"):
        raise ValueError(
            "RUNTIME_FIRST_ENABLED_UNRESOLVABLE: settings object has no "
            "runtime_first_pacing_enabled attribute -- pass the real "
            "AppSettings/application_settings instance, never guess True."
        )
    return bool(settings.runtime_first_pacing_enabled)
