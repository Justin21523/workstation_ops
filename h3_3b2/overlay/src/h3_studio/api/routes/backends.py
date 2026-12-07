# backend/src/h3_studio/api/routes/backends.py
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from h3_studio.db.models import Candidate, Clip, NotificationEvent
from h3_studio.domain.enums import CandidateStatus
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.errors import ComfyUIError
from h3_studio.integrations.comfyui.types import ComfyUIHealth
from h3_studio.notification_bots import discord_status
from h3_studio.notifications import reconcile_discord_reviews
from h3_studio.workflows.capabilities import (
    CapabilityReconciliationError,
    parse_h3_object_info,
    reconcile_manifest_capability,
)
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.projection import WorkflowProjection, project_workflow
from h3_studio.workflows.registry import WorkflowSetRegistry

router = APIRouter(prefix="/backends", tags=["backends"])


class SemanticControlSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_key: str
    workflow_mode: str
    supports_start: bool
    supports_continue: bool
    video_context_allowed: tuple[int, ...]
    audio_context_minimum: int | None
    audio_context_maximum: int | None
    reference_slots: int
    protected_controls: tuple[str, ...]
    adjustable_controls: tuple[str, ...]
    fixed_controls: tuple[str, ...]
    unsupported_controls: tuple[str, ...]
    defaults: dict[str, object]
    manifest_version: int
    capability_inventory: tuple[dict[str, object], ...]


class WorkflowTemplateSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    filename: str
    sha256: str
    version: str
    node_count: int
    node_types: tuple[str, ...]


@router.get("/comfyui/workflows", response_model=tuple[WorkflowTemplateSummary, ...])
def comfyui_workflows(request: Request) -> tuple[WorkflowTemplateSummary, ...]:
    """List validated read-only workflow templates from the configured root."""
    settings = request.app.state.settings
    try:
        loaded = WorkflowTemplateLoader(settings.resolved_workflow_template_root).list_templates()
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="configured ComfyUI workflow directory is unavailable",
        ) from exc
    return tuple(
        WorkflowTemplateSummary(
            filename=workflow.path.name,
            sha256=workflow.sha256,
            version=workflow.version,
            node_count=len(workflow.node_index),
            node_types=tuple(sorted({str(node["type"]) for node in workflow.node_index.values()})),
        )
        for workflow in loaded
    )


@router.get("/comfyui/semantic-controls", response_model=tuple[SemanticControlSummary, ...])
def comfyui_semantic_controls() -> tuple[SemanticControlSummary, ...]:
    """Expose only manifest-backed controls; arbitrary node inputs stay private."""
    registry = ManifestRegistry.load_builtin()
    summaries: list[SemanticControlSummary] = []
    for manifest in registry.all():
        video = manifest.capabilities.video_context
        audio = manifest.capabilities.audio_context
        summaries.append(
            SemanticControlSummary(
                profile_key=manifest.profile_key,
                workflow_mode=manifest.workflow_mode.value,
                supports_start=manifest.capabilities.supports_start,
                supports_continue=manifest.capabilities.supports_continue,
                video_context_allowed=video.allowed_values if video else (),
                audio_context_minimum=audio.minimum if audio else None,
                audio_context_maximum=audio.maximum if audio else None,
                reference_slots=len(manifest.reference_slots),
                protected_controls=(
                    "identity",
                    "voice_slot",
                    "reference_path",
                    "latent_load_save",
                    "canonical_source",
                ),
                adjustable_controls=tuple(
                    item
                    for item, enabled in (
                        ("seed", True),
                        ("prompt", True),
                        ("video_context", video is not None),
                        ("audio_context", audio is not None),
                    )
                    if enabled
                ),
                fixed_controls=("sampler", "scheduler", "model_loaders"),
                unsupported_controls=("resolution", "fps", "audio_sample_rate", "cfg", "steps"),
                defaults={
                    "video_context": manifest.defaults.video_context,
                    "audio_context": manifest.defaults.audio_context,
                    "ref_image_size": manifest.defaults.ref_image_size,
                },
                manifest_version=manifest.manifest_version,
                capability_inventory=tuple(
                    item.model_dump(mode="json") for item in manifest.controls
                ),
            )
        )
    return tuple(summaries)


@router.get("/comfyui/h3-capabilities")
async def comfyui_h3_capabilities(request: Request) -> tuple[dict[str, object], ...]:
    """Compare installed H3 node maxima with manifest/injector-safe capabilities."""

    settings = request.app.state.settings
    try:
        async with ComfyUIClient(
            settings.comfyui_base_url,
            timeout_sec=settings.comfyui_timeout_sec,
        ) as client:
            installed = parse_h3_object_info(await client.object_info("MiniMaxH3ReferenceToVideo"))
    except (ComfyUIError, CapabilityReconciliationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="installed H3 capability information is unavailable or invalid",
        ) from exc
    return tuple(
        asdict(reconciliation)
        for reconciliation in (
            reconcile_manifest_capability(manifest, installed)
            for manifest in ManifestRegistry.load_builtin().all()
        )
    )


@router.get(
    "/comfyui/workflow-controls/{profile_key}",
    response_model=WorkflowProjection,
)
def comfyui_workflow_controls(profile_key: str, request: Request) -> WorkflowProjection:
    """Project one golden template into semantic controls for the GUI."""

    manifests = ManifestRegistry.load_builtin()
    try:
        manifest = manifests.get(profile_key)
        workflow_set = WorkflowSetRegistry.load_builtin(manifests).set_for_profile(profile_key)
        if workflow_set is None or workflow_set.validation_state != "PRODUCTION_VALIDATED":
            raise ValueError("workflow profile is not production validated")
        return project_workflow(
            manifest,
            WorkflowTemplateLoader(request.app.state.settings.resolved_workflow_template_root),
        )
    except (ValueError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="workflow profile cannot be projected from its validated template",
        ) from exc


@router.get("/comfyui/health", response_model=ComfyUIHealth)
async def comfyui_health(request: Request) -> ComfyUIHealth:
    settings = request.app.state.settings
    try:
        async with ComfyUIClient(
            settings.comfyui_base_url,
            timeout_sec=settings.comfyui_timeout_sec,
        ) as client:
            return await client.health()
    except ComfyUIError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ComfyUI is unavailable or returned an invalid response",
        ) from exc


@router.get("/discord/status")
def discord_backend_status(request: Request) -> dict[str, object]:
    """Expose Discord gateway state without exposing credentials or tokens."""
    settings = request.app.state.settings
    state = discord_status()
    with request.app.state.session_factory() as session:
        notification_backlog = (
            session.scalar(
                select(func.count(NotificationEvent.id)).where(
                    NotificationEvent.acknowledged_at.is_(None),
                )
            )
            or 0
        )
        active_remote_reviews = (
            session.scalar(
                select(func.count(NotificationEvent.id))
                .join(Candidate, NotificationEvent.candidate_id == Candidate.id)
                .join(Clip, Candidate.clip_id == Clip.id)
                .where(
                    NotificationEvent.event_type == "REVIEW_PENDING",
                    NotificationEvent.acknowledged_at.is_(None),
                    Candidate.status == CandidateStatus.REVIEW_PENDING,
                    Candidate.superseded_at.is_(None),
                    Clip.canonical_candidate_id.is_(None),
                )
            )
            or 0
        )
    state.update(
        configured=bool(
            settings.discord_enabled
            and settings.discord_bot_token
            and settings.discord_application_id
        ),
        remote_actions_enabled=bool(
            settings.discord_enabled
            and settings.discord_bot_token
        ),
        authorized_channel_id=settings.discord_channel_id,
        guild_id=settings.discord_guild_id,
        interaction_scope=(
            "all-guild-channels"
            if not settings.discord_interaction_channel_id
            else settings.discord_interaction_channel_id
        ),
        reconciliation_status=state.get("reconciliation_status", "HEALTHY"),
        pending_reviews=active_remote_reviews,
        active_remote_reviews=active_remote_reviews,
        notification_backlog=notification_backlog,
        last_action_result=state.get("last_action_result") or "—",
    )
    return state


@router.post("/discord/reconcile")
def reconcile_discord(request: Request) -> dict[str, object]:
    """Reconcile active review candidates with Discord notification deliveries."""
    settings = request.app.state.settings
    factory = request.app.state.session_factory
    with factory() as session:
        result = reconcile_discord_reviews(session, settings)
        session.commit()
    from h3_studio.notification_bots import _discord_runtime

    _discord_runtime["reconciliation_status"] = "HEALTHY"
    return {"status": "ok", **result}
