from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.session import create_database_engine
from h3_studio.integrations.llm.errors import LLMRuntimeError
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.resource_manager import RuntimeBusyError, RuntimeResourceManager
from h3_studio.integrations.runtime.service import (
    RuntimeService,
    classify_llm_startup_failure,
    verify_process_identity,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def test_process_identity_verification() -> None:
    assert not verify_process_identity(999999, "llama-server")


@pytest.mark.asyncio
async def test_resource_manager_state_machine() -> None:
    mgr = RuntimeResourceManager()
    assert mgr.state == "IDLE"
    assert mgr.owner == "NONE"
    assert not mgr.transition_in_progress

    async def dummy_ok():
        pass

    await mgr.transition_to("LLM_READY", dummy_ok, reason="test_start")
    assert mgr.state == "LLM_READY"
    assert mgr.owner == "LLM"
    assert len(mgr.history) == 1
    assert mgr.history[0]["result"] == "SUCCESS"


@pytest.mark.asyncio
async def test_resource_manager_recovers_to_idle_after_failed_transition() -> None:
    mgr = RuntimeResourceManager()
    recovered: list[bool] = []

    async def fail() -> None:
        raise RuntimeError("startup oom")

    async def recover() -> bool:
        recovered.append(True)
        return True

    with pytest.raises(RuntimeError, match="startup oom"):
        await mgr.transition_to("LLM_READY", fail, recover=recover)

    assert recovered == [True]
    assert mgr.state == "IDLE"
    assert mgr.owner == "NONE"
    assert mgr.history[-1]["result"] == "RECOVERED"
    assert "startup oom" in (mgr.history[-1]["error_summary"] or "")


@pytest.mark.asyncio
async def test_llm_process_exit_is_reported_without_waiting_for_health_timeout(
    settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = settings.project_root / "model.gguf"
    model.write_bytes(b"test")
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(model),
        "endpoint": "http://127.0.0.1:18080",
        "startup_timeout_sec": 120,
        "health_poll_interval_sec": 2,
    }

    class ExitedProcess:
        pid = 999999
        returncode = 11
        stderr = None
        stdout = None

    async def spawn(*_args: object, **_kwargs: object) -> ExitedProcess:
        return ExitedProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(LLMRuntimeError) as error:
        await service.start_llm_process()
    assert error.value.error_code == "LLM_PROCESS_EXITED"
    assert error.value.exit_code == 11


@pytest.mark.asyncio
async def test_switch_to_llm_never_spawns_a_real_process_in_test_environment(
    settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LF2-R4T-F14-B3-4V regression: an app-managed switch(LLM) call, with
    NO test-installed stub for start_llm_process (the real, unmocked
    implementation), must never reach a real subprocess spawn just because
    get_active_llm_profile() falls back to _builtin_llm_profile()'s
    APP_MANAGED default. This is exactly the shape every approve-and-
    continue test exercises via auto_prepare_next_candidate -- without this
    guard, any such test intermittently orphaned a genuine llama-server
    process (see the full B3-4V investigation)."""
    service = RuntimeService(settings)
    assert settings.environment == "test"

    def fail_if_called(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(
            "asyncio.create_subprocess_exec must never be reached from a "
            "real, unmocked switch(LLM) call in test environment"
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_if_called)

    status = await service.switch(RuntimeMode.LLM)
    assert status is not None
    assert service.llm_startup.get("resource_transition") is not None


@pytest.mark.asyncio
async def test_switch_to_llm_still_uses_explicit_test_stub_when_installed(
    settings,
) -> None:
    """The guard must not blanket-disable real switch() behavior for a test
    that deliberately installs its own start_llm_process stub (matching
    test_app_managed_llm_waits_for_stable_gpu_readiness's existing pattern)."""
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(settings.project_root / "model.gguf"),
        "min_free_vram_mb": 100,
    }
    service.get_runtime_policy = lambda: {
        "transition_timeout_sec": 1,
        "health_poll_interval_sec": 0,
        "llm_resource_stable_samples": 1,
    }

    async def gpu_snapshot() -> dict[str, object]:
        return {"vram_free_mb": 200}

    async def free_comfy() -> None:
        return None

    started = False

    async def start_llm() -> None:
        nonlocal started
        started = True

    async def status() -> object:
        return object()

    service.get_gpu_memory_snapshot = gpu_snapshot
    service.free_comfy_memory = free_comfy
    service.start_llm_process = start_llm
    service.status = status

    await service.switch(RuntimeMode.LLM)
    assert started is True


@pytest.mark.asyncio
async def test_resource_manager_locking() -> None:
    mgr = RuntimeResourceManager()

    async def dummy_slow():
        await asyncio.sleep(0.3)

    async def dummy_quick():
        pass

    task = asyncio.create_task(mgr.transition_to("LLM_READY", dummy_slow))
    await asyncio.sleep(0.01)  # Yield to allow the background task to start

    with pytest.raises(RuntimeBusyError):
        await mgr.transition_to("COMFYUI_READY", dummy_quick)

    await task


def test_model_registry_crud_endpoints(settings) -> None:
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    app = create_app(settings, startup_recovery=no_recovery)
    fake_model = Path("/tmp/fake_model_for_testing.gguf")
    fake_model.write_text("dummy model content")

    try:
        with TestClient(app) as client:
            payload = {
                "canonical_path": fake_model.as_posix(),
                "display_name": "Test Planning Qwen 35B",
                "category": "LLM",
                "checksum": "dummy-sha256",
                "size_bytes": 1000,
            }

            response = client.post("/api/v1/models", json=payload)
            assert response.status_code == 200, response.text
            data = response.json()
            model_id = data["id"]
            assert data["display_name"] == "Test Planning Qwen 35B"
            assert data["status"] == "AVAILABLE"

            response_dup = client.post("/api/v1/models", json=payload)
            assert response_dup.status_code == 409

            response_del = client.delete(f"/api/v1/models/{model_id}")
            assert response_del.status_code == 200

            assert fake_model.is_file()
            assert fake_model.read_text() == "dummy model content"

    finally:
        if fake_model.is_file():
            fake_model.unlink()
        engine.dispose()


def test_vram_policy_check_and_block() -> None:
    settings = AppSettings()
    service = RuntimeService(settings)

    async def mock_vram_mb():
        return 256

    service.get_current_free_vram_mb = mock_vram_mb

    async def trigger_render():
        min_vram_mb = 1024
        free_vram = await service.get_current_free_vram_mb()
        if free_vram < min_vram_mb:
            raise RuntimeError(f"Low free VRAM: {free_vram} MB")

    with pytest.raises(RuntimeError) as exc_info:
        asyncio.run(trigger_render())
    assert "Low free VRAM" in str(exc_info.value)


def test_llm_startup_failure_classification_uses_process_evidence() -> None:
    assert classify_llm_startup_failure("CUDA error: out of memory") == "CUDA_OUT_OF_MEMORY"
    assert classify_llm_startup_failure("GGML_ASSERT: invalid tensor") == "GGML_ASSERT"
    assert classify_llm_startup_failure("bind failed: address already in use") == "PORT_CONFLICT"


@pytest.mark.asyncio
async def test_app_managed_llm_waits_for_stable_gpu_readiness(
    settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(settings.project_root / "model.gguf"),
        "min_free_vram_mb": 100,
    }
    samples = iter(({"vram_free_mb": 50}, {"vram_free_mb": 150}, {"vram_free_mb": 160}))
    observed: list[str] = []

    async def gpu_snapshot() -> dict[str, object]:
        return next(samples)

    async def free_comfy() -> None:
        observed.append("free")

    async def start_llm() -> None:
        observed.append("start")

    async def status() -> object:
        return object()

    service.get_gpu_memory_snapshot = gpu_snapshot
    service.free_comfy_memory = free_comfy
    service.start_llm_process = start_llm
    service.status = status
    service.get_runtime_policy = lambda: {
        "transition_timeout_sec": 1,
        "health_poll_interval_sec": 0,
        "llm_resource_stable_samples": 2,
    }

    await service.switch(RuntimeMode.LLM)
    assert observed == ["free", "start"]
    assert service.llm_startup["resource_transition"]["safe_state"]["stable_samples"] == 2


@pytest.mark.asyncio
async def test_app_managed_llm_is_not_spawned_when_gpu_never_reaches_safe_state(
    settings,
) -> None:
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(settings.project_root / "model.gguf"),
        "min_free_vram_mb": 100,
    }
    service.get_runtime_policy = lambda: {
        "transition_timeout_sec": 0.01,
        "health_poll_interval_sec": 0,
        "llm_resource_stable_samples": 2,
    }
    spawned = False

    async def gpu_snapshot() -> dict[str, object]:
        return {"vram_free_mb": 10}

    async def free_comfy() -> None:
        pass

    async def start_llm() -> None:
        nonlocal spawned
        spawned = True

    async def status() -> object:
        return object()

    service.get_gpu_memory_snapshot = gpu_snapshot
    service.free_comfy_memory = free_comfy
    service.start_llm_process = start_llm
    service.status = status

    with pytest.raises(LLMRuntimeError, match="safe threshold"):
        await service.switch(RuntimeMode.LLM)
    assert not spawned
