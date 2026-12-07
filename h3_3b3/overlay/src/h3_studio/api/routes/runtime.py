from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from h3_studio.audit_log import record_operator_audit
from h3_studio.db.models import ApplicationSettings, RenderJob
from h3_studio.domain.enums import RenderJobStatus
from h3_studio.integrations.comfyui.h3_compatibility import check_h3_comfyui_compatibility
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.resource_manager import RuntimeBusyError
from h3_studio.integrations.runtime.service import RuntimeService

router = APIRouter(prefix="/runtime", tags=["runtime"])


def _assert_no_active_render(service: RuntimeService) -> None:
    if service.session_factory:
        with service.session_factory() as session:
            active = session.scalar(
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
            if active is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Operation blocked: Candidate render job {active.id} is currently {active.status.value}",
                )


class RuntimeSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: RuntimeMode


class RuntimeStatusResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    mode: RuntimeMode
    switching: bool
    active_resource: str | None
    detail: str | None = None
    state: str
    owner: str
    transition_in_progress: bool
    last_error: str | None
    llm_available: bool | None
    comfyui_available: bool | None
    llm_pid: int | None
    llm_ownership: str
    comfyui_ownership: str
    gpu: dict[str, int | str | None] | None
    llm_startup: dict[str, Any] | None = None
    # Dual-GPU workstation identity (PCI BDF -> owner), the declared topology
    # and the model id discovered from an EXTERNAL LLM's /v1/models. None when
    # no device identity is declared (shared-GPU deployments).
    device_owners: dict[str, str] | None = None
    gpu_topology: dict[str, Any] | None = None
    llm_model: str | None = None
    # PR-5A: read-only H3/ComfyUI compatibility readiness evidence -- never
    # affects runtime mode/switching; queried fresh on every call, not
    # cached, since the underlying file/root can change without an app
    # restart.
    h3_compatibility: dict[str, Any] | None = None


class RuntimePolicyPatchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    release_llm_before_render: bool | None = None
    reload_llm_after_render: bool | None = None
    keep_comfyui_available: bool | None = None
    release_gpu_when_paused: bool | None = None
    idle_llm_unload_timeout_sec: int | None = None
    transition_timeout_sec: int | None = None
    max_transition_retries: int | None = None
    min_free_vram_warning_mb: int | None = None
    max_simultaneous_render_jobs: int | None = None
    pause_on_transition_failure: bool | None = None


def _service(request: Request) -> RuntimeService:
    service = request.app.state.runtime_service
    if not isinstance(service, RuntimeService):
        raise RuntimeError("runtime service is not initialized")
    return service


def _operator_context(request: Request) -> tuple[str, str | None]:
    return request.headers.get("x-h3-source", "DESKTOP"), request.headers.get("x-h3-actor-id")


@router.get("/status", response_model=RuntimeStatusResponse)
@router.get("/state", response_model=RuntimeStatusResponse)
async def runtime_status(request: Request) -> RuntimeStatusResponse:
    res = await _service(request).status()
    settings = request.app.state.settings
    compatibility = check_h3_comfyui_compatibility(settings.resolved_comfyui_installation_root)
    return RuntimeStatusResponse(**res, h3_compatibility=compatibility.as_dict())


@router.post("/switch", response_model=RuntimeStatusResponse)
async def runtime_switch(payload: RuntimeSwitchRequest, request: Request) -> RuntimeStatusResponse:
    source, actor_id = _operator_context(request)
    service = _service(request)
    if payload.mode in (RuntimeMode.IDLE, RuntimeMode.LLM):
        _assert_no_active_render(service)
    try:
        await service.switch(payload.mode)
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    except Exception as exc:
        if service.session_factory:
            with service.session_factory() as session:
                record_operator_audit(
                    session,
                    action="runtime_switch",
                    source=source,
                    actor_id=actor_id,
                    resource_type="runtime",
                    resource_id=None,
                    outcome="FAILED",
                    detail={"mode": payload.mode.value, "error": str(exc)[:300]},
                )
                session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    if service.session_factory:
        with service.session_factory() as session:
            record_operator_audit(
                session,
                action="runtime_switch",
                source=source,
                actor_id=actor_id,
                resource_type="runtime",
                resource_id=None,
                outcome="SUCCEEDED",
                detail={"mode": payload.mode.value},
            )
            session.commit()
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/release", response_model=RuntimeStatusResponse)
async def runtime_release(request: Request) -> RuntimeStatusResponse:
    source, actor_id = _operator_context(request)
    service = _service(request)
    _assert_no_active_render(service)
    try:
        await service.switch(RuntimeMode.IDLE)
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    except Exception as exc:
        if service.session_factory:
            with service.session_factory() as session:
                record_operator_audit(
                    session,
                    action="runtime_release",
                    source=source,
                    actor_id=actor_id,
                    resource_type="runtime",
                    resource_id=None,
                    outcome="FAILED",
                    detail={"error": str(exc)[:300]},
                )
                session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    if service.session_factory:
        with service.session_factory() as session:
            record_operator_audit(
                session,
                action="runtime_release",
                source=source,
                actor_id=actor_id,
                resource_type="runtime",
                resource_id=None,
                outcome="SUCCEEDED",
            )
            session.commit()
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/llm/start", response_model=RuntimeStatusResponse)
async def start_llm(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    try:
        await service.switch(RuntimeMode.LLM)
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/llm/stop", response_model=RuntimeStatusResponse)
async def stop_llm(request: Request) -> RuntimeStatusResponse:
    service = _service(request)

    async def action() -> None:
        await service.stop_llm_process()

    try:
        await service.resource_manager.transition_to("IDLE", action, reason="manual_llm_stop")
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/llm/restart", response_model=RuntimeStatusResponse)
async def restart_llm(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    try:
        await service.stop_llm_process()
        await service.switch(RuntimeMode.LLM)
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/comfyui/start", response_model=RuntimeStatusResponse)
async def start_comfyui(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    profile = service.get_active_comfyui_profile()
    if profile.get("ownership") != "APP_MANAGED":
        raise HTTPException(
            status_code=400, detail="Cannot start ComfyUI: Service is configured as EXTERNAL"
        )
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/comfyui/stop", response_model=RuntimeStatusResponse)
async def stop_comfyui(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    _assert_no_active_render(service)
    profile = service.get_active_comfyui_profile()
    if profile.get("ownership") != "APP_MANAGED":
        raise HTTPException(
            status_code=400, detail="Cannot stop ComfyUI: Service is configured as EXTERNAL"
        )
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/comfyui/free-memory", response_model=RuntimeStatusResponse)
async def free_comfyui_memory_endpoint(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    _assert_no_active_render(service)
    await service.free_comfy_memory()
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/prepare-planning", response_model=RuntimeStatusResponse)
async def prepare_planning(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    _assert_no_active_render(service)

    async def action() -> None:
        await service.free_comfy_memory()
        await service.start_llm_process()

    try:
        await service.resource_manager.transition_to("LLM_READY", action, reason="prepare_planning")
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.post("/prepare-render", response_model=RuntimeStatusResponse)
async def prepare_render(request: Request) -> RuntimeStatusResponse:
    service = _service(request)
    policy = service.get_runtime_policy()
    min_vram_mb = policy.get("min_free_vram_warning_mb") or 1024

    async def action() -> None:
        free_vram = await service.get_current_free_vram_mb()
        if policy.get("release_llm_before_render", True) or (
            free_vram > 0 and free_vram < min_vram_mb
        ):
            await service.stop_llm_process()
            free_vram = await service.get_current_free_vram_mb()
        if free_vram > 0 and free_vram < min_vram_mb:
            raise RuntimeError(
                f"Not enough free GPU memory for render preparation. Current free: {free_vram} MiB. Required: {min_vram_mb} MiB"
            )
        await service.load_comfy_models_process()

    try:
        await service.resource_manager.transition_to(
            "COMFYUI_READY", action, reason="prepare_render"
        )
    except RuntimeBusyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="RESOURCE_TRANSITION_IN_PROGRESS"
        ) from exc
    res = await service.status()
    return RuntimeStatusResponse(**res)


@router.patch("/policy")
def patch_runtime_policy(payload: RuntimePolicyPatchPayload, request: Request) -> dict[str, Any]:
    service = _service(request)
    if service.session_factory:
        with service.session_factory() as session:
            row = session.scalar(
                select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
            )
            if not row:
                row = ApplicationSettings(scope_key="default", settings_json={})
                session.add(row)

            if "runtime_policy" not in row.settings_json:
                row.settings_json["runtime_policy"] = {}

            policy = row.settings_json["runtime_policy"]
            for k, v in payload.model_dump(exclude_unset=True).items():
                if v is not None:
                    policy[k] = v

            from sqlalchemy.orm.attributes import flag_modified

            flag_modified(row, "settings_json")
            session.commit()
            return {"status": "SUCCESS", "policy": policy}
    raise HTTPException(status_code=500, detail="runtime service not initialized")


@router.get("/transition-history")
async def get_transition_history(request: Request) -> list[dict[str, Any]]:
    service = _service(request)
    return service.resource_manager.history
