"""Dual-GPU runtime ownership: physical-device identity (PCI BDF) and owner handoff.

Covers the dual-GPU workstation contract where an EXTERNAL, persistent local
LLM (``qwen-local-llm.service``) owns one physical device (R9700, PCI
``0000:05:00.0``) while ComfyUI / MiniMax H3 owns another (RTX 5080, PCI
``0000:01:00.0``):

* ``normalize_bdf`` / ``GpuTopology`` / ``select_nvidia_gpu_element`` (the
  device-identity layer);
* ``AppSettings`` BDF normalization and loud rejection of invalid BDFs;
* ``RuntimeService.switch()`` on a dual-GPU layout: no cross-device handoff
  (no ``free_comfy_memory`` before planning, no ``stop_llm_process`` before
  rendering, no global state flip) plus per-device owner records;
* shared-GPU backward compatibility (the historical handoff is preserved
  whenever either BDF is undeclared);
* EXTERNAL vs APP_MANAGED error conversion in ``_verify_llm_connection``;
* served-model discovery caching and settings fallback in
  ``create_llm_provider``.

Fully deterministic: no network, no subprocess, no nvidia-smi.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from h3_studio.core.config import AppSettings
from h3_studio.integrations.llm.errors import LLMProviderUnavailable, LLMRuntimeError
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import LLMHealth
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.gpu_topology import (
    GpuTopology,
    normalize_bdf,
    select_nvidia_gpu_element,
)
from h3_studio.integrations.runtime.service import RuntimeService, RuntimeStatus

# ---------------------------------------------------------------------------
# 1. Device identity: normalize_bdf
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("00000000:01:00.0", "0000:01:00.0"),  # nvidia-smi 8-digit domain
        ("0000:01:00.0", "0000:01:00.0"),  # sysfs/lspci 4-digit domain
        ("01:00.0", "0000:01:00.0"),  # domain omitted entirely
    ],
)
def test_normalize_bdf_canonical_forms(raw, expected):
    assert normalize_bdf(raw) == expected


def test_normalize_bdf_unset_returns_none():
    assert normalize_bdf(None) is None
    assert normalize_bdf("") is None


def test_normalize_bdf_invalid_raises():
    with pytest.raises(ValueError):
        normalize_bdf("not-a-bdf")


# ---------------------------------------------------------------------------
# 2. GpuTopology: separate_devices + device_owners
# ---------------------------------------------------------------------------


def test_topology_separate_devices_requires_both_and_different():
    assert (
        GpuTopology(llm_bdf="0000:05:00.0", render_bdf="0000:01:00.0").separate_devices is True
    )
    assert GpuTopology(llm_bdf="0000:05:00.0").separate_devices is False
    assert GpuTopology(render_bdf="0000:01:00.0").separate_devices is False
    assert GpuTopology(llm_bdf="0000:01:00.0", render_bdf="0000:01:00.0").separate_devices is False
    assert GpuTopology().separate_devices is False


def test_topology_device_owners_external_llm():
    topology = GpuTopology(llm_bdf="0000:05:00.0", render_bdf="0000:01:00.0")
    assert topology.device_owners(llm_ownership="EXTERNAL") == {
        "0000:05:00.0": "QWEN_LOCAL_LLM",
        "0000:01:00.0": "COMFYUI_H3",
    }


# ---------------------------------------------------------------------------
# 3. nvidia-smi XML element selection by BDF
# ---------------------------------------------------------------------------

NVIDIA_SMI_XML = """\
<nvidia_smi_log>
  <gpu id="00000000:01:00.0"><name>RTX 5080</name></gpu>
  <gpu id="00000000:05:00.0"><name>R9700</name></gpu>
</nvidia_smi_log>
"""


def test_select_gpu_element_matches_declared_bdf():
    root = ET.fromstring(NVIDIA_SMI_XML)
    match = select_nvidia_gpu_element(root, "0000:05:00.0")
    assert match is not None
    assert match.get("id") == "00000000:05:00.0"


def test_select_gpu_element_without_bdf_returns_first():
    root = ET.fromstring(NVIDIA_SMI_XML)
    first = select_nvidia_gpu_element(root, None)
    assert first is not None
    assert first.get("id") == "00000000:01:00.0"


def test_select_gpu_element_returns_none_when_no_device_matches():
    root = ET.fromstring(NVIDIA_SMI_XML)
    assert select_nvidia_gpu_element(root, "0000:99:00.0") is None


# ---------------------------------------------------------------------------
# 4. AppSettings BDF normalization / validation
# ---------------------------------------------------------------------------


def test_app_settings_normalizes_both_gpu_bdfs(tmp_path):
    settings = AppSettings(
        llm_gpu_bdf="00000000:05:00.0",
        comfyui_gpu_bdf="0000:01:00.0",
        environment="test",
        project_root=tmp_path,
    )
    assert settings.llm_gpu_bdf == "0000:05:00.0"
    assert settings.comfyui_gpu_bdf == "0000:01:00.0"


def test_app_settings_rejects_invalid_gpu_bdf(tmp_path):
    with pytest.raises(ValidationError):
        AppSettings(
            llm_gpu_bdf="definitely-not-a-bdf",
            environment="test",
            project_root=tmp_path,
        )


# ---------------------------------------------------------------------------
# 5-7. RuntimeService.switch() on dual-GPU vs shared-GPU layouts
# ---------------------------------------------------------------------------

LLM_BDF = "0000:05:00.0"  # R9700, owned by qwen-local-llm.service
RENDER_BDF = "0000:01:00.0"  # RTX 5080, owned by ComfyUI / MiniMax H3


def _external_llm_profile(gpu_bdf: str | None = LLM_BDF) -> dict:
    profile = {
        "id": "external-llm",
        "ownership": "EXTERNAL",
        "endpoint": "http://127.0.0.1:18080",
        "model_id": "auto",
        "timeout_sec": 5,
    }
    if gpu_bdf is not None:
        profile["gpu_bdf"] = gpu_bdf
    return profile


def _external_comfy_profile(gpu_bdf: str | None = RENDER_BDF) -> dict:
    profile = {
        "id": "external-comfy",
        "ownership": "EXTERNAL",
        "endpoint": "http://127.0.0.1:18188",
        "timeout_sec": 5,
    }
    if gpu_bdf is not None:
        profile["gpu_bdf"] = gpu_bdf
    return profile


def _app_managed_llm_profile(gpu_bdf: str | None = LLM_BDF) -> dict:
    profile = _external_llm_profile(gpu_bdf)
    profile["ownership"] = "APP_MANAGED"
    return profile


def _make_service(
    settings: AppSettings,
    monkeypatch: pytest.MonkeyPatch,
    llm_profile: dict,
    comfy_profile: dict,
) -> RuntimeService:
    service = RuntimeService(settings, None)
    monkeypatch.setattr(service, "get_active_llm_profile", lambda: dict(llm_profile))
    monkeypatch.setattr(service, "get_active_comfyui_profile", lambda: dict(comfy_profile))
    return service


def _stub_switch_path(service: RuntimeService, monkeypatch: pytest.MonkeyPatch) -> dict:
    """Stub every network/process side effect of switch() and count the calls."""
    calls = {"verify": 0, "free_comfy": 0, "stop_llm": 0, "load_comfy": 0}

    async def _verify(profile, probe_inference=True):
        calls["verify"] += 1

    async def _free_comfy(session=None):
        calls["free_comfy"] += 1

    async def _stop_llm(session=None):
        calls["stop_llm"] += 1

    async def _load_comfy(session=None):
        calls["load_comfy"] += 1

    async def _status():
        return RuntimeStatus(
            mode=RuntimeMode.IDLE,
            switching=False,
            active_resource=None,
            llm_available=True,
            comfyui_available=True,
        )

    monkeypatch.setattr(service, "_verify_llm_connection", _verify)
    monkeypatch.setattr(service, "free_comfy_memory", _free_comfy)
    monkeypatch.setattr(service, "stop_llm_process", _stop_llm)
    monkeypatch.setattr(service, "load_comfy_models_process", _load_comfy)
    monkeypatch.setattr(service, "get_current_free_vram_mb", AsyncMock(return_value=16384))
    monkeypatch.setattr(
        service, "get_gpu_memory_snapshot", AsyncMock(return_value={"vram_free_mb": 16384})
    )
    monkeypatch.setattr(service, "status", _status)
    return calls


def _dual_gpu_service(settings, monkeypatch) -> RuntimeService:
    return _make_service(
        settings,
        monkeypatch,
        _external_llm_profile(LLM_BDF),
        _external_comfy_profile(RENDER_BDF),
    )


async def test_dual_gpu_external_llm_is_detected(settings, monkeypatch):
    service = _dual_gpu_service(settings, monkeypatch)
    assert service.is_dual_gpu_external_llm() is True


async def test_dual_gpu_switch_llm_performs_no_handoff(settings, monkeypatch):
    service = _dual_gpu_service(settings, monkeypatch)
    calls = _stub_switch_path(service, monkeypatch)

    await service.switch(RuntimeMode.LLM)

    # Only the external LLM health check ran: ComfyUI was NOT released and no
    # process was signalled, because the two owners live on different devices.
    assert calls["verify"] == 1
    assert calls["free_comfy"] == 0
    assert calls["stop_llm"] == 0

    # No global state flip: the shared-GPU state machine is left untouched so
    # a render on the other device may be in flight.
    assert service.resource_manager.state == "IDLE"
    assert service.resource_manager.owner == "NONE"

    # Per-device ownership was recorded informationally.
    assert service.resource_manager.device_owners == {
        LLM_BDF: "QWEN_LOCAL_LLM",
        RENDER_BDF: "COMFYUI_H3",
    }


async def test_dual_gpu_switch_render_keeps_external_llm_running(settings, monkeypatch):
    service = _dual_gpu_service(settings, monkeypatch)
    calls = _stub_switch_path(service, monkeypatch)

    await service.switch(RuntimeMode.RENDER)

    # The external LLM on the other device must keep running: render preparation
    # never releases it, while the render-side handoff (loading Comfy models)
    # still happens on the render device.
    assert calls["stop_llm"] == 0
    assert calls["load_comfy"] == 1
    assert service.resource_manager.state == "COMFYUI_READY"
    assert service.resource_manager.owner == "RENDER"


async def test_shared_gpu_switch_llm_preserves_historical_handoff(settings, monkeypatch):
    service = _make_service(
        settings,
        monkeypatch,
        _external_llm_profile(gpu_bdf=None),
        _external_comfy_profile(gpu_bdf=None),
    )
    assert service.is_dual_gpu_external_llm() is False
    calls = _stub_switch_path(service, monkeypatch)

    await service.switch(RuntimeMode.LLM)

    # Historical single-shared-GPU contract: ComfyUI must release the device
    # before the LLM can claim it.
    assert calls["free_comfy"] == 1
    assert calls["stop_llm"] == 0
    assert service.resource_manager.state == "LLM_READY"
    assert service.resource_manager.owner == "LLM"


def test_app_managed_llm_is_never_dual_gpu(settings, monkeypatch):
    service = _make_service(
        settings,
        monkeypatch,
        _app_managed_llm_profile(LLM_BDF),
        _external_comfy_profile(RENDER_BDF),
    )
    # The devices genuinely are separate...
    assert service.gpu_topology().separate_devices is True
    # ...but an APP_MANAGED LLM is H3's own process and always shares the
    # historical handoff path, so dual-GPU mode never applies.
    assert service.is_dual_gpu_external_llm() is False


# ---------------------------------------------------------------------------
# 8. _verify_llm_connection error conversion (EXTERNAL vs APP_MANAGED)
# ---------------------------------------------------------------------------


async def _install_failing_health(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _failing_health(self) -> LLMHealth:
        raise LLMProviderUnavailable("connection refused")

    monkeypatch.setattr(LlamaCppProvider, "health", _failing_health)


async def test_external_llm_unavailable_is_converted_to_runtime_error(settings, monkeypatch):
    service = RuntimeService(settings, None)
    await _install_failing_health(monkeypatch)

    with pytest.raises(LLMRuntimeError) as exc_info:
        await service._verify_llm_connection(_external_llm_profile(gpu_bdf=None))

    assert exc_info.value.error_code == "EXTERNAL_LLM_UNAVAILABLE"
    # H3 reports the external service as unavailable and explicitly states it
    # will not manage that service's lifecycle.
    assert "does not start or restart" in str(exc_info.value)
    assert "qwen-local-llm.service" in str(exc_info.value)


async def test_app_managed_llm_unavailable_is_not_converted(settings, monkeypatch):
    service = RuntimeService(settings, None)
    await _install_failing_health(monkeypatch)

    with pytest.raises(LLMProviderUnavailable) as exc_info:
        await service._verify_llm_connection(_app_managed_llm_profile(gpu_bdf=None))

    # APP_MANAGED: the original provider error surfaces unchanged (H3 owns the
    # process and may start/restart it), never the external-service message.
    assert not isinstance(exc_info.value, LLMRuntimeError)
    assert str(exc_info.value) == "connection refused"


# ---------------------------------------------------------------------------
# 9. Served-model discovery: caching and fallback
# ---------------------------------------------------------------------------


async def test_external_llm_discovered_model_is_cached(settings, monkeypatch):
    service = RuntimeService(settings, None)

    async def _healthy(self) -> LLMHealth:
        return LLMHealth(available=True, provider="llama.cpp", model="Some-Model.gguf")

    async def _discover(endpoint: str, timeout_sec: float) -> str | None:
        return "Some-Model.gguf"

    monkeypatch.setattr(LlamaCppProvider, "health", _healthy)
    monkeypatch.setattr(service, "_discover_llm_model_id", _discover)

    await service._verify_llm_connection(_external_llm_profile(gpu_bdf=None))

    assert service._discovered_llm_model == "Some-Model.gguf"
    provider = service.create_llm_provider(_external_llm_profile(gpu_bdf=None))
    try:
        # profile model_id "auto" resolves to the discovered served model.
        assert provider.model_id == "Some-Model.gguf"
    finally:
        await provider.close()


async def test_external_llm_model_falls_back_to_settings_when_not_discovered(settings, monkeypatch):
    service = RuntimeService(settings, None)

    async def _healthy(self) -> LLMHealth:
        return LLMHealth(available=True, provider="llama.cpp", model=None)

    async def _discover(endpoint: str, timeout_sec: float) -> str | None:
        return None

    monkeypatch.setattr(LlamaCppProvider, "health", _healthy)
    monkeypatch.setattr(service, "_discover_llm_model_id", _discover)

    await service._verify_llm_connection(_external_llm_profile(gpu_bdf=None))

    assert service._discovered_llm_model is None
    provider = service.create_llm_provider(_external_llm_profile(gpu_bdf=None))
    try:
        # Without a discovered id, the process-level setting is the fallback.
        assert provider.model_id == Path(service.settings.llm_model_id).name
    finally:
        await provider.close()
