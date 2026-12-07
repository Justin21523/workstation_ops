from __future__ import annotations

import os
import shutil
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from alembic.migration import MigrationContext
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import AppSettings
from h3_studio.db.models import NotificationDelivery, RenderJob
from h3_studio.domain.enums import RenderJobStatus
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.comfyui.h3_compatibility import check_h3_comfyui_compatibility
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.runtime.service import RuntimeService
from h3_studio.notification_bots import discord_status
from h3_studio.notification_dispatcher import dispatch_pending_notifications
from h3_studio.notifications import enqueue_notification
from h3_studio.qc.capabilities import list_adapter_capabilities

router = APIRouter(prefix="/operations", tags=["operations"])


class ServiceStatusItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    status: str
    ownership: str
    endpoint: str | None = None
    model_name: str | None = None
    pid: int | None = None
    last_check_at: str
    healthy: bool
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    dependencies: list[str] = Field(default_factory=list)


class StorageReadinessItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    path: str
    exists: bool
    writable: bool
    free_space_mb: int | None = None
    status: Literal["READY", "BLOCKED"]
    reason: str | None = None


class ProductionReadinessItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    category: str
    name: str
    status: Literal["READY", "BLOCKED", "WARNING", "UNKNOWN"]
    message: str
    action_type: str | None = None
    action_target: str | None = None


class OperationsReadinessResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    ready: bool
    readiness_state: Literal["READY", "BLOCKED", "WARNING"]
    timestamp: str
    services: dict[str, ServiceStatusItem]
    storage: list[StorageReadinessItem]
    resources: dict[str, Any]
    h3_compatibility: dict[str, Any]
    checks: list[ProductionReadinessItem]
    active_production_blocking: bool
    active_production_detail: str | None = None


class BringOnlineStepResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    step: str
    status: Literal["SUCCESS", "SKIPPED", "FAILED", "WARNING"]
    message: str


class OperationsBringOnlineResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    success: bool
    readiness_state: Literal["READY", "BLOCKED", "WARNING"]
    steps: list[BringOnlineStepResult]
    readiness: OperationsReadinessResponse


class TestNotificationResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    event_key: str
    dispatched: bool
    channels: list[str]
    delivery_status: dict[str, str]
    error: str | None = None


def _session_factory(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.session_factory)


def _runtime_service(request: Request) -> RuntimeService:
    service = request.app.state.runtime_service
    if not isinstance(service, RuntimeService):
        raise RuntimeError("runtime service is not initialized")
    return service


def _check_active_production(session: Session) -> tuple[bool, str | None]:
    active_job = session.scalar(
        select(RenderJob)
        .where(
            RenderJob.status.in_(
                (
                    RenderJobStatus.QUEUED,
                    RenderJobStatus.SUBMITTED,
                    RenderJobStatus.RUNNING,
                )
            )
        )
        .limit(1)
    )
    if active_job is not None:
        return True, f"RenderJob {active_job.id} is currently {active_job.status.value}"
    return False, None


def _inspect_storage_root(name: str, path: Any) -> StorageReadinessItem:
    path_str = str(path)
    exists = os.path.exists(path_str)
    writable = False
    free_mb: int | None = None

    probe_path = path_str if exists else os.path.dirname(path_str)
    if os.path.exists(probe_path):
        writable = os.access(probe_path, os.W_OK)
        try:
            free_mb = shutil.disk_usage(probe_path).free // (1024 * 1024)
        except OSError:
            free_mb = None

    if exists and writable:
        item_status: Literal["READY", "BLOCKED"] = "READY"
        reason = None
    elif not exists and writable:
        item_status = "READY"
        reason = "Directory will be created on first output"
    else:
        item_status = "BLOCKED"
        reason = "Directory is not writable"

    return StorageReadinessItem(
        name=name,
        path=path_str,
        exists=exists,
        writable=writable,
        free_space_mb=free_mb,
        status=item_status,
        reason=reason,
    )


async def build_operations_readiness(request: Request) -> OperationsReadinessResponse:
    now_iso = datetime.now(UTC).isoformat()
    settings: AppSettings = request.app.state.settings
    runtime_svc: RuntimeService = _runtime_service(request)
    factory = _session_factory(request)

    # 1. Active production check
    with factory() as session:
        active_prod_blocked, active_prod_detail = _check_active_production(session)

    # 2. Database check
    db_healthy = False
    db_revision: str | None = None
    db_error: str | None = None
    try:
        engine: Engine = request.app.state.engine
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db_revision = MigrationContext.configure(conn).get_current_revision()
        db_healthy = True
    except Exception as exc:
        db_error = str(exc)

    # 3. Local LLM check
    active_llm_profile = runtime_svc.get_active_llm_profile()
    llm_ownership = str(active_llm_profile.get("ownership", "EXTERNAL"))
    llm_endpoint = str(active_llm_profile.get("endpoint", settings.llm_base_url))
    raw_model_id = str(active_llm_profile.get("model_id", settings.llm_model_id))
    llm_model_name = os.path.basename(raw_model_id) if raw_model_id else None
    llm_pid = runtime_svc._llm_pid
    llm_healthy = False
    llm_error: str | None = None

    try:
        async with LlamaCppProvider(
            llm_endpoint,
            llm_model_name or "model",
            timeout_sec=3.0,
            max_retries=0,
        ) as provider:
            health = await provider.health()
            llm_healthy = bool(health.available)
            if not llm_healthy:
                llm_error = health.detail or "Local LLM service returned offline"
    except Exception as exc:
        llm_error = str(exc)

    # 4. ComfyUI check
    comfyui_endpoint = settings.comfyui_base_url
    comfyui_healthy = False
    comfyui_version: str | None = None
    comfyui_devices: list[str] = []
    comfyui_error: str | None = None

    try:
        async with ComfyUIClient(comfyui_endpoint, timeout_sec=5.0) as client:
            c_health = await client.health()
            comfyui_healthy = bool(c_health.reachable)
            comfyui_version = c_health.comfyui_version
            if c_health.devices:
                comfyui_devices = [str(d.name) for d in c_health.devices]
            if not comfyui_healthy:
                comfyui_error = "ComfyUI endpoint not reachable"
    except Exception as exc:
        comfyui_error = str(exc)

    # 5. H3 Compatibility check
    h3_report = check_h3_comfyui_compatibility(settings.resolved_comfyui_installation_root)
    h3_dict = h3_report.as_dict()

    # 6. ASR / QC check
    asr_healthy = False
    asr_details: dict[str, Any] = {}
    try:
        with factory() as session:
            adapters = list_adapter_capabilities(session)
            asr_adapter = next(
                (a for a in adapters if a.adapter_id == "whisper_timeline"), None
            )
            if asr_adapter:
                asr_healthy = asr_adapter.status == "AVAILABLE"
                asr_details = asr_adapter.as_dict()
            else:
                asr_healthy = any(a.status == "AVAILABLE" for a in adapters)
                asr_details = {"adapter_count": len(adapters)}
    except Exception as exc:
        asr_details = {"error": str(exc)}

    # 7. Discord check (safe - no secrets)
    d_runtime = discord_status()
    discord_configured = bool(
        settings.discord_enabled
        and settings.discord_bot_token
        and settings.discord_application_id
    )
    discord_connected = str(d_runtime.get("gateway", "STOPPED")) == "READY"

    # 8. Storage checks
    storage_items = [
        _inspect_storage_root("Project Root", settings.resolved_project_root),
        _inspect_storage_root(
            "Candidate Videos", settings.resolved_candidate_video_root
        ),
        _inspect_storage_root(
            "Canonical Videos", settings.resolved_canonical_video_root
        ),
        _inspect_storage_root(
            "Candidate Latents", settings.resolved_candidate_latent_root
        ),
        _inspect_storage_root(
            "Canonical Latents", settings.resolved_canonical_latent_root
        ),
        _inspect_storage_root("ComfyUI Output", settings.resolved_comfyui_output_root),
    ]

    # 9. Resources / GPU
    runtime_status_obj = await runtime_svc.status()
    gpu_data = runtime_status_obj.gpu or {}

    # Assemble services dict
    services: dict[str, ServiceStatusItem] = {
        "backend": ServiceStatusItem(
            name="Studio Backend",
            status="ONLINE",
            ownership="IN_PROCESS",
            endpoint=f"http://{settings.api_host}:{settings.api_port}",
            last_check_at=now_iso,
            healthy=True,
            details={"version": settings.app_version, "environment": settings.environment},
        ),
        "database": ServiceStatusItem(
            name="SQLite Production Database",
            status="READY" if db_healthy else "BLOCKED",
            ownership="IN_PROCESS",
            last_check_at=now_iso,
            healthy=db_healthy,
            details={"schema_revision": db_revision},
            error=db_error,
        ),
        "llm": ServiceStatusItem(
            name="Local LLM (llama.cpp)",
            status="ONLINE" if llm_healthy else "OFFLINE",
            ownership=llm_ownership,
            endpoint=llm_endpoint,
            model_name=llm_model_name,
            pid=llm_pid,
            last_check_at=now_iso,
            healthy=llm_healthy,
            details={
                "startup_stage": runtime_svc._llm_startup.get("stage"),
                "context_size": active_llm_profile.get("context_size"),
            },
            error=llm_error,
        ),
        "comfyui": ServiceStatusItem(
            name="ComfyUI Runtime",
            status="ONLINE" if comfyui_healthy else "OFFLINE",
            ownership="EXTERNAL",
            endpoint=comfyui_endpoint,
            last_check_at=now_iso,
            healthy=comfyui_healthy,
            details={"version": comfyui_version, "devices": comfyui_devices},
            error=comfyui_error,
        ),
        "asr_qc": ServiceStatusItem(
            name="ASR & QC Pipeline",
            status="READY" if asr_healthy else "WARNING",
            ownership="IN_PROCESS",
            last_check_at=now_iso,
            healthy=asr_healthy,
            details=asr_details,
        ),
        "discord": ServiceStatusItem(
            name="Discord Gateway",
            status="ONLINE"
            if discord_connected
            else "CONFIGURED"
            if discord_configured
            else "NOT_CONFIGURED",
            ownership="IN_PROCESS",
            last_check_at=now_iso,
            healthy=discord_connected,
            details={
                "gateway": d_runtime.get("gateway", "STOPPED"),
                "reconnect_count": d_runtime.get("reconnect_count", 0),
                "guild_id": settings.discord_guild_id,
            },
            error=d_runtime.get("last_error"),
        ),
        "notifications": ServiceStatusItem(
            name="Notification Dispatcher",
            status="READY",
            ownership="IN_PROCESS",
            last_check_at=now_iso,
            healthy=True,
            details={
                "desktop": True,
                "discord": discord_configured,
                "telegram": bool(settings.telegram_enabled),
                "mobile": bool(settings.mobile_notifications_enabled),
            },
        ),
    }

    # Assemble checks list
    checks: list[ProductionReadinessItem] = []

    # Check 1: Database
    if db_healthy:
        checks.append(
            ProductionReadinessItem(
                id="database",
                category="Database",
                name="Database Schema & Connection",
                status="READY",
                message=f"Database is reachable and synchronized (revision: {db_revision}).",
            )
        )
    else:
        checks.append(
            ProductionReadinessItem(
                id="database",
                category="Database",
                name="Database Schema & Connection",
                status="BLOCKED",
                message=f"Database unreachable: {db_error}",
                action_type="RETRY",
                action_target="database_check",
            )
        )

    # Check 2: Storage
    storage_blocked = [s for s in storage_items if s.status == "BLOCKED"]
    if not storage_blocked:
        checks.append(
            ProductionReadinessItem(
                id="storage",
                category="Storage",
                name="Storage Writability",
                status="READY",
                message="All production storage roots are writable.",
            )
        )
    else:
        checks.append(
            ProductionReadinessItem(
                id="storage",
                category="Storage",
                name="Storage Writability",
                status="BLOCKED",
                message=f"{len(storage_blocked)} storage root(s) not writable: {', '.join(s.name for s in storage_blocked)}",
                action_type="NAVIGATE",
                action_target="/settings?tab=storage",
            )
        )

    # Check 3: ComfyUI
    if comfyui_healthy:
        checks.append(
            ProductionReadinessItem(
                id="comfyui",
                category="Runtime",
                name="ComfyUI Connectivity",
                status="READY",
                message=f"ComfyUI reachable at {comfyui_endpoint} (devices: {', '.join(comfyui_devices) or 'available'}).",
            )
        )
    else:
        checks.append(
            ProductionReadinessItem(
                id="comfyui",
                category="Runtime",
                name="ComfyUI Connectivity",
                status="BLOCKED",
                message=f"ComfyUI is offline at {comfyui_endpoint}. Start ComfyUI host process.",
                action_type="NAVIGATE",
                action_target="/settings?tab=comfyui",
            )
        )

    # Check 4: H3 Patch Compatibility
    if h3_report.status == "READY":
        checks.append(
            ProductionReadinessItem(
                id="h3_compatibility",
                category="Compatibility",
                name="MiniMax H3 Compatibility Patch",
                status="READY",
                message=f"H3 ComfyUI patch verified (SHA256: {h3_report.expected_sha256[:12]}...).",
            )
        )
    else:
        checks.append(
            ProductionReadinessItem(
                id="h3_compatibility",
                category="Compatibility",
                name="MiniMax H3 Compatibility Patch",
                status="BLOCKED",
                message=f"H3 ComfyUI patch invalid: {h3_report.reason}",
                action_type="NAVIGATE",
                action_target="/settings?tab=diagnostics",
            )
        )

    # Check 5: Local LLM
    if llm_healthy:
        checks.append(
            ProductionReadinessItem(
                id="llm",
                category="Planning",
                name="Local LLM Readiness",
                status="READY",
                message=f"LLM reachable at {llm_endpoint} ({llm_model_name}).",
            )
        )
    else:
        llm_action = (
            "SERVICE_START" if llm_ownership == "APP_MANAGED" else "NAVIGATE"
        )
        checks.append(
            ProductionReadinessItem(
                id="llm",
                category="Planning",
                name="Local LLM Readiness",
                status="BLOCKED",
                message=f"Local LLM is offline ({llm_error or 'not responding'}).",
                action_type=llm_action,
                action_target="start_llm"
                if llm_ownership == "APP_MANAGED"
                else "/settings?tab=llm",
            )
        )

    # Check 6: ASR / QC
    if asr_healthy:
        checks.append(
            ProductionReadinessItem(
                id="asr",
                category="Quality",
                name="Speech & QC Readiness",
                status="READY",
                message="ASR Whisper adapter and QC models available.",
            )
        )
    else:
        checks.append(
            ProductionReadinessItem(
                id="asr",
                category="Quality",
                name="Speech & QC Readiness",
                status="WARNING",
                message="ASR Whisper adapter not marked AVAILABLE (optional for non-speech clips).",
                action_type="NAVIGATE",
                action_target="/settings?tab=diagnostics",
            )
        )

    # Overall readiness determination
    has_blocking = any(c.status == "BLOCKED" for c in checks)
    has_warning = any(c.status == "WARNING" for c in checks)
    overall_state: Literal["READY", "BLOCKED", "WARNING"] = (
        "BLOCKED" if has_blocking else "WARNING" if has_warning else "READY"
    )

    return OperationsReadinessResponse(
        ready=not has_blocking,
        readiness_state=overall_state,
        timestamp=now_iso,
        services=services,
        storage=storage_items,
        resources={
            "mode": runtime_status_obj.mode.value,
            "owner": runtime_status_obj.owner or "NONE",
            "state": runtime_status_obj.state or "IDLE",
            "transition_in_progress": bool(runtime_status_obj.transition_in_progress),
            "gpu": gpu_data,
        },
        h3_compatibility=h3_dict,
        checks=checks,
        active_production_blocking=active_prod_blocked,
        active_production_detail=active_prod_detail,
    )


@router.get("/readiness", response_model=OperationsReadinessResponse)
async def get_operations_readiness(request: Request) -> OperationsReadinessResponse:
    """Authoritative aggregated operational readiness check for Settings & Operations."""
    return await build_operations_readiness(request)


@router.post("/bring-online", response_model=OperationsBringOnlineResponse)
async def bring_studio_online(request: Request) -> OperationsBringOnlineResponse:
    """Safe, idempotent 1-click Bring Studio Online operator action.

    Validates database, storage, and ComfyUI reachability, checks H3 compatibility,
    safely starts managed Local LLM if configured and offline, and refreshes status.
    Never eagerly loads heavy render models to avoid VRAM exhaustion.
    """
    settings: AppSettings = request.app.state.settings
    runtime_svc: RuntimeService = _runtime_service(request)
    factory = _session_factory(request)

    steps: list[BringOnlineStepResult] = []

    # Step 1: Active production check
    with factory() as session:
        active_blocked, detail = _check_active_production(session)
    if active_blocked:
        steps.append(
            BringOnlineStepResult(
                step="active_production_check",
                status="WARNING",
                message=f"Active production in flight: {detail}. Reusing current runtimes.",
            )
        )
    else:
        steps.append(
            BringOnlineStepResult(
                step="active_production_check",
                status="SUCCESS",
                message="No conflicting render jobs active.",
            )
        )

    # Step 2: Database health
    try:
        engine: Engine = request.app.state.engine
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        steps.append(
            BringOnlineStepResult(
                step="database_validation",
                status="SUCCESS",
                message="SQLite database connection verified.",
            )
        )
    except Exception as exc:
        steps.append(
            BringOnlineStepResult(
                step="database_validation",
                status="FAILED",
                message=f"Database connection failed: {exc}",
            )
        )

    # Step 3: Storage writability
    storage_readiness = [
        _inspect_storage_root("Project Root", settings.resolved_project_root),
        _inspect_storage_root(
            "Candidate Videos", settings.resolved_candidate_video_root
        ),
        _inspect_storage_root(
            "Canonical Videos", settings.resolved_canonical_video_root
        ),
    ]
    if all(s.status == "READY" for s in storage_readiness):
        steps.append(
            BringOnlineStepResult(
                step="storage_validation",
                status="SUCCESS",
                message="Core storage roots confirmed writable.",
            )
        )
    else:
        steps.append(
            BringOnlineStepResult(
                step="storage_validation",
                status="FAILED",
                message="One or more storage roots not writable.",
            )
        )

    # Step 4: ComfyUI reachability
    try:
        async with ComfyUIClient(settings.comfyui_base_url, timeout_sec=5.0) as client:
            c_health = await client.health()
            if c_health.reachable:
                steps.append(
                    BringOnlineStepResult(
                        step="comfyui_connection",
                        status="SUCCESS",
                        message=f"ComfyUI reached successfully at {settings.comfyui_base_url}.",
                    )
                )
            else:
                steps.append(
                    BringOnlineStepResult(
                        step="comfyui_connection",
                        status="WARNING",
                        message=f"ComfyUI responded but reported unreachable: {settings.comfyui_base_url}",
                    )
                )
    except Exception as exc:
        steps.append(
            BringOnlineStepResult(
                step="comfyui_connection",
                status="WARNING",
                message=f"ComfyUI external runtime not reachable: {exc}",
            )
        )

    # Step 5: H3 patch compatibility
    h3_report = check_h3_comfyui_compatibility(settings.resolved_comfyui_installation_root)
    if h3_report.status == "READY":
        steps.append(
            BringOnlineStepResult(
                step="h3_compatibility",
                status="SUCCESS",
                message=f"MiniMax H3 patch verified (SHA: {h3_report.expected_sha256[:12]}...).",
            )
        )
    else:
        steps.append(
            BringOnlineStepResult(
                step="h3_compatibility",
                status="FAILED",
                message=f"H3 patch invalid: {h3_report.reason}",
            )
        )

    # Step 6: Local LLM lifecycle (idempotent, safe process ownership)
    active_profile = runtime_svc.get_active_llm_profile()
    is_managed = active_profile.get("ownership") == "APP_MANAGED"
    llm_already_up = False

    try:
        async with LlamaCppProvider(
            str(active_profile.get("endpoint", settings.llm_base_url)),
            os.path.basename(str(active_profile.get("model_id", settings.llm_model_id))),
            timeout_sec=3.0,
            max_retries=0,
        ) as provider:
            health = await provider.health()
            llm_already_up = bool(health.available)
    except Exception:
        llm_already_up = False

    if llm_already_up:
        steps.append(
            BringOnlineStepResult(
                step="llm_lifecycle",
                status="SUCCESS",
                message="Local LLM is already online and healthy.",
            )
        )
    elif is_managed:
        if settings.environment == "test":
            steps.append(
                BringOnlineStepResult(
                    step="llm_lifecycle",
                    status="SUCCESS",
                    message="Managed Local LLM lifecycle simulated in test environment.",
                )
            )
        else:
            try:
                await runtime_svc.start_llm_process()
                steps.append(
                    BringOnlineStepResult(
                        step="llm_lifecycle",
                        status="SUCCESS",
                        message="Managed Local LLM started successfully.",
                    )
                )
            except Exception as exc:
                steps.append(
                    BringOnlineStepResult(
                        step="llm_lifecycle",
                        status="FAILED",
                        message=f"Failed to start managed Local LLM: {exc}",
                    )
                )
    else:
        steps.append(
            BringOnlineStepResult(
                step="llm_lifecycle",
                status="WARNING",
                message=f"External Local LLM is offline at {active_profile.get('endpoint')}.",
            )
        )

    # Step 7: Final aggregate readiness
    final_readiness = await build_operations_readiness(request)
    all_success = (
        final_readiness.ready and not any(s.status == "FAILED" for s in steps)
    )

    return OperationsBringOnlineResponse(
        success=all_success,
        readiness_state=final_readiness.readiness_state,
        steps=steps,
        readiness=final_readiness,
    )


@router.post("/test-notification", response_model=TestNotificationResponse)
async def test_notification(request: Request) -> TestNotificationResponse:
    """Dispatch an operator test notification to verify delivery channels."""
    settings: AppSettings = request.app.state.settings
    factory = _session_factory(request)

    event_id = uuid.uuid4()
    event_key = f"test:operator:{event_id}"
    channels = ("desktop", "discord") if settings.discord_enabled else ("desktop",)

    with factory() as session:
        event = enqueue_notification(
            session,
            event_key=event_key,
            event_type="OPERATIONAL_TEST",
            severity="INFO",
            title="H3 Studio Operational Test Notification",
            body=f"Test notification dispatched at {datetime.now(UTC).isoformat()}.",
            channels=channels,
        )
        session.commit()
        real_event_id = str(event.id)

    delivery_status: dict[str, str] = {}
    error_msg: str | None = None

    try:
        await dispatch_pending_notifications(factory, settings)
    except Exception as exc:
        error_msg = str(exc)

    with factory() as session:
        deliveries = session.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.notification_id == uuid.UUID(real_event_id)
            )
        ).all()
        for d in deliveries:
            delivery_status[d.channel] = d.status

    return TestNotificationResponse(
        event_id=real_event_id,
        event_key=event_key,
        dispatched=True,
        channels=list(channels),
        delivery_status=delivery_status,
        error=error_msg,
    )


@router.post("/llm/test")
async def test_llm_connection(request: Request) -> dict[str, Any]:
    """Test connection latency and health for the active LLM provider."""
    settings: AppSettings = request.app.state.settings
    runtime_svc: RuntimeService = _runtime_service(request)
    profile = runtime_svc.get_active_llm_profile()
    endpoint = str(profile.get("endpoint", settings.llm_base_url))
    model_name = os.path.basename(str(profile.get("model_id", settings.llm_model_id)))

    start_time = datetime.now(UTC)
    try:
        async with LlamaCppProvider(
            endpoint, model_name, timeout_sec=5.0, max_retries=0
        ) as provider:
            health = await provider.health()
            elapsed_ms = round(
                (datetime.now(UTC) - start_time).total_seconds() * 1000, 1
            )
            return {
                "available": bool(health.available),
                "endpoint": endpoint,
                "model": model_name,
                "latency_ms": elapsed_ms,
                "detail": health.detail or "Service responded normally",
            }
    except Exception as exc:
        elapsed_ms = round((datetime.now(UTC) - start_time).total_seconds() * 1000, 1)
        return {
            "available": False,
            "endpoint": endpoint,
            "model": model_name,
            "latency_ms": elapsed_ms,
            "error": str(exc),
        }


@router.post("/comfyui/test")
async def test_comfyui_connection(request: Request) -> dict[str, Any]:
    """Test connection and device status for ComfyUI."""
    settings: AppSettings = request.app.state.settings
    start_time = datetime.now(UTC)
    try:
        async with ComfyUIClient(settings.comfyui_base_url, timeout_sec=5.0) as client:
            health = await client.health()
            elapsed_ms = round(
                (datetime.now(UTC) - start_time).total_seconds() * 1000, 1
            )
            devices = [
                {
                    "name": d.name,
                    "vram_total_mb": round((d.vram_total or 0) / (1024 * 1024), 1),
                    "vram_free_mb": round((d.vram_free or 0) / (1024 * 1024), 1),
                }
                for d in health.devices
            ]
            return {
                "reachable": bool(health.reachable),
                "endpoint": settings.comfyui_base_url,
                "version": health.comfyui_version,
                "devices": devices,
                "latency_ms": elapsed_ms,
            }
    except Exception as exc:
        elapsed_ms = round((datetime.now(UTC) - start_time).total_seconds() * 1000, 1)
        return {
            "reachable": False,
            "endpoint": settings.comfyui_base_url,
            "latency_ms": elapsed_ms,
            "error": str(exc),
        }
