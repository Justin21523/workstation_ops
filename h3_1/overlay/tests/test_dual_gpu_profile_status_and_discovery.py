"""Dual-GPU workstation: profile schema, status reporting, failure paths and model discovery.

Complements test_dual_gpu_runtime_ownership.py (identity + switch semantics). Hermetic: no network,
no subprocess, no nvidia-smi, no real llama-server.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from h3_studio.api.routes.application_settings import RuntimeProfileRequest
from h3_studio.core.config import AppSettings
from h3_studio.integrations.llm.errors import LLMRuntimeError
from h3_studio.integrations.runtime import service as service_module
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.gpu_topology import GpuTopology, resolve_topology
from h3_studio.integrations.runtime.service import RuntimeService

R9700 = "0000:05:00.0"
RTX = "0000:01:00.0"


def _external_llm(**extra: Any) -> dict[str, Any]:
    return {"ownership": "EXTERNAL", "endpoint": "http://127.0.0.1:8080", "model_id": "M.gguf", **extra}


def _comfy(**extra: Any) -> dict[str, Any]:
    return {"ownership": "EXTERNAL", "endpoint": "http://127.0.0.1:8188", **extra}


def _service(
    settings: AppSettings, llm: dict[str, Any], comfy: dict[str, Any]
) -> tuple[RuntimeService, list[str]]:
    service = RuntimeService(settings)
    calls: list[str] = []
    service.get_active_llm_profile = lambda: llm  # type: ignore[method-assign]
    service.get_active_comfyui_profile = lambda: comfy  # type: ignore[method-assign]

    async def free_comfy_memory(session: Any = None) -> None:
        calls.append("free_comfy")

    async def stop_llm_process(session: Any = None) -> None:
        calls.append("stop_llm")

    async def load_comfy(session: Any = None) -> None:
        calls.append("load_comfy")

    async def verify(profile: dict[str, Any], *, probe_inference: bool = False) -> None:
        calls.append("verify_llm")

    async def free_vram() -> int:
        return 12_000

    async def snapshot() -> dict[str, Any]:
        return {}

    async def status() -> str:
        return "STATUS"

    service.free_comfy_memory = free_comfy_memory  # type: ignore[method-assign]
    service.stop_llm_process = stop_llm_process  # type: ignore[method-assign]
    service.load_comfy_models_process = load_comfy  # type: ignore[method-assign]
    service._verify_llm_connection = verify  # type: ignore[method-assign]
    service.get_current_free_vram_mb = free_vram  # type: ignore[method-assign]
    service.get_gpu_memory_snapshot = snapshot  # type: ignore[method-assign]
    service.status = status  # type: ignore[method-assign,assignment]
    return service, calls


# ------------------------------------------------------------------ profile schema / precedence


def test_profile_api_schema_normalizes_and_rejects_bdf() -> None:
    ok = RuntimeProfileRequest(name="q", endpoint="http://127.0.0.1:8080", gpu_bdf="00000000:05:00.0")
    assert ok.gpu_bdf == R9700
    assert RuntimeProfileRequest(name="q", endpoint="http://x").gpu_bdf is None
    with pytest.raises(ValidationError):
        RuntimeProfileRequest(name="q", endpoint="http://x", gpu_bdf="gpu1")
    # the stored profile carries the normalized identity
    assert RuntimeProfileRequest(name="q", endpoint="http://x", gpu_bdf="05:00.0").model_dump()["gpu_bdf"] == R9700


def test_profile_gpu_bdf_overrides_process_settings(tmp_path: Path) -> None:
    settings = AppSettings(environment="test", project_root=tmp_path, llm_gpu_bdf=RTX, comfyui_gpu_bdf=RTX)
    topology = resolve_topology(settings=settings, llm_profile={"gpu_bdf": R9700}, comfyui_profile={"gpu_bdf": RTX})
    assert topology == GpuTopology(R9700, RTX)
    assert resolve_topology(settings=settings, llm_profile={}, comfyui_profile={}) == GpuTopology(RTX, RTX)


# ------------------------------------------------------------------------ switch edge cases


async def test_dual_gpu_failure_is_recorded_and_state_untouched(settings: AppSettings) -> None:
    service, _calls = _service(settings, _external_llm(gpu_bdf=R9700), _comfy(gpu_bdf=RTX))

    async def boom(profile: dict[str, Any], *, probe_inference: bool = False) -> None:
        raise LLMRuntimeError("EXTERNAL_LLM_UNAVAILABLE", "down", startup_stage="LLM_HEALTH_WAIT")

    service._verify_llm_connection = boom  # type: ignore[method-assign]
    with pytest.raises(LLMRuntimeError):
        await service.switch(RuntimeMode.LLM)
    assert service.resource_manager.state == "IDLE"
    assert service.resource_manager.history[-1]["result"] == "FAILED"
    assert "down" in (service.resource_manager.history[-1]["error_summary"] or "")


async def test_dual_gpu_switch_llm_keeps_a_live_render_state(settings: AppSettings) -> None:
    service, calls = _service(settings, _external_llm(gpu_bdf=R9700), _comfy(gpu_bdf=RTX))
    service.resource_manager.state = "RENDERING"
    service.resource_manager.owner = "RENDER"
    await service.switch(RuntimeMode.LLM)
    assert (service.resource_manager.state, service.resource_manager.owner) == ("RENDERING", "RENDER")
    assert calls == ["verify_llm"]  # nothing released, nothing started, nothing stopped
    assert service.resource_manager.history[-1]["reason"] == "dual_gpu_external_llm_ready"


async def test_shared_gpu_render_still_releases_the_llm(settings: AppSettings) -> None:
    service, calls = _service(settings, _external_llm(), _comfy())
    await service.switch(RuntimeMode.RENDER)
    assert "stop_llm" in calls  # release_llm_before_render default, shared GPU


async def test_same_device_for_both_owners_is_not_dual(settings: AppSettings) -> None:
    service, calls = _service(settings, _external_llm(gpu_bdf=RTX), _comfy(gpu_bdf=RTX))
    assert service.is_dual_gpu_external_llm() is False
    await service.switch(RuntimeMode.LLM)
    assert "free_comfy" in calls


async def test_stop_llm_process_is_a_noop_for_external_profiles(settings: AppSettings) -> None:
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: _external_llm(gpu_bdf=R9700)  # type: ignore[method-assign]
    service._llm_pid = 4242  # a recorded pid must never be signalled for an EXTERNAL profile
    await service.stop_llm_process()
    assert service._llm_pid == 4242


# ---------------------------------------------------------------------------------- status


async def test_status_reports_device_owners_and_topology(
    settings: AppSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Health:
        available = True
        devices: tuple[Any, ...] = ()

    class FakeComfy:
        def __init__(self, *_a: Any, **_k: Any) -> None: ...

        async def __aenter__(self) -> FakeComfy:
            return self

        async def __aexit__(self, *_a: Any) -> None:
            return None

        async def health(self) -> Health:
            return Health()

    monkeypatch.setattr(service_module, "ComfyUIClient", FakeComfy)

    async def ok(self: RuntimeService, profile: dict[str, Any], *, probe_inference: bool = False) -> None:
        self._discovered_llm_model = "Served.gguf"

    monkeypatch.setattr(RuntimeService, "_verify_llm_connection", ok)

    declared = RuntimeService(settings)
    declared.get_active_llm_profile = lambda: _external_llm(gpu_bdf=R9700)  # type: ignore[method-assign]
    declared.get_active_comfyui_profile = lambda: _comfy(gpu_bdf=RTX)  # type: ignore[method-assign]
    status = await declared.status()
    assert status.device_owners == {R9700: "QWEN_LOCAL_LLM", RTX: "COMFYUI_H3"}
    assert status.gpu_topology is not None and status.gpu_topology["separate_devices"] is True
    assert status.llm_model == "Served.gguf"

    undeclared = RuntimeService(settings)
    undeclared.get_active_llm_profile = lambda: _external_llm()  # type: ignore[method-assign]
    undeclared.get_active_comfyui_profile = lambda: _comfy()  # type: ignore[method-assign]
    plain = await undeclared.status()
    assert plain.device_owners is None and plain.gpu_topology is None


# ------------------------------------------------------------------------ model discovery


async def test_discover_llm_model_id_reads_v1_models(settings: AppSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "Qwen-test.gguf"}]})
        return httpx.Response(404)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        service_module.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    service = RuntimeService(settings)
    assert await service._discover_llm_model_id("http://127.0.0.1:8080", 2.0) == "Qwen-test.gguf"
    assert await service._discover_llm_model_id("http://127.0.0.1:8080/v1", 2.0) == "Qwen-test.gguf"
    assert seen[0] == "http://127.0.0.1:8080/v1/models"


@pytest.mark.parametrize(
    "response",
    [httpx.Response(404), httpx.Response(200, json={"data": []}), httpx.Response(200, content=b"not json")],
)
async def test_discover_llm_model_id_failure_modes_return_none(
    settings: AppSettings, monkeypatch: pytest.MonkeyPatch, response: httpx.Response
) -> None:
    real = httpx.AsyncClient
    monkeypatch.setattr(
        service_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(lambda _r: response), **kw),
    )
    assert await RuntimeService(settings)._discover_llm_model_id("http://127.0.0.1:8080", 2.0) is None


async def test_explicit_profile_model_id_is_respected_over_discovery(settings: AppSettings) -> None:
    service = RuntimeService(settings)
    service._discovered_llm_model = "Discovered.gguf"
    provider = service.create_llm_provider(_external_llm(model_id="Pinned.gguf"))
    try:
        assert provider.model_id == "Pinned.gguf"
    finally:
        await provider.close()
