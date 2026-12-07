from __future__ import annotations

import asyncio
import os
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from h3_studio.integrations.llm.errors import LLMRuntimeError
from h3_studio.integrations.runtime.adaptive_profiles import (
    ProfileTier,
    get_fallback_tier,
    select_adaptive_profile,
    validate_ram_guard,
)
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.resource_snapshot import (
    ProcessSnapshot,
    ResourceSnapshot,
    classify_process_ownership,
)
from h3_studio.integrations.runtime.service import (
    RuntimeService,
    classify_llm_startup_failure,
)


def _make_dummy_snapshot(
    gpu_total: float = 16303.0,
    gpu_free: float = 11000.0,
    ram_total: float = 64000.0,
    ram_avail: float = 20000.0,
    processes: list[ProcessSnapshot] | None = None,
) -> ResourceSnapshot:
    return ResourceSnapshot(
        timestamp="2026-09-18T20:00:00",
        gpu_name="NVIDIA GeForce RTX 5080",
        gpu_total_mb=gpu_total,
        gpu_free_mb=gpu_free,
        gpu_used_mb=gpu_total - gpu_free,
        gpu_processes=processes or [],
        system_ram_total_mb=ram_total,
        system_ram_free_mb=ram_avail,
        system_ram_available_mb=ram_avail,
        system_swap_total_mb=8192.0,
        system_swap_used_mb=0.0,
        comfyui_state={"available": True},
        llm_state={"stage": "IDLE"},
    )


def test_resource_snapshot_structure_and_usable_vram() -> None:
    snapshot = _make_dummy_snapshot(gpu_total=16000.0, gpu_free=11000.0)
    assert snapshot.usable_vram_mb(headroom_mb=1536.0) == 9464.0
    data = snapshot.to_dict()
    assert data["usable_vram_mb"] == 9464.0
    assert data["gpu_name"] == "NVIDIA GeForce RTX 5080"
    assert data["system_ram_available_mb"] == 20000.0


def test_classify_process_ownership_protection() -> None:
    current_pid = os.getpid()
    managed_pids = {99991, 99992}

    # External processes (like unrelated pid 1, ComfyUI pid 2803180, Xorg pid 3119)
    assert classify_process_ownership(1, app_managed_pids=managed_pids) == "EXTERNAL"
    assert classify_process_ownership(2803180, app_managed_pids=managed_pids) == "EXTERNAL"
    assert classify_process_ownership(3119, app_managed_pids=managed_pids) == "EXTERNAL"

    # App-managed process
    assert classify_process_ownership(99991, app_managed_pids=managed_pids) == "APP_MANAGED"
    assert classify_process_ownership(current_pid, current_app_pid=current_pid) == "APP_MANAGED"


def test_classify_llm_startup_failure_fit_and_cuda_oom() -> None:
    fit_err = "common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 20, abort"
    assert classify_llm_startup_failure(fit_err) == "FIT_PARAMS_FAILED"

    cuda_err = "CUDA error: out of memory in ggml_cuda_compute_forward"
    assert classify_llm_startup_failure(cuda_err) == "CUDA_OUT_OF_MEMORY"

    malloc_err = "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 11420 MiB: cudaMalloc failed: out of memory"
    assert classify_llm_startup_failure(malloc_err) == "CUDA_OUT_OF_MEMORY"


def test_adaptive_profile_selection_ladder() -> None:
    base = {
        "id": "test-profile",
        "model_id": "/path/to/model.gguf",
        "context_size": 65536,
    }

    # Free VRAM = 11000 -> Usable = 9464 -> Tier: ADAPTIVE_FIT
    s_high = _make_dummy_snapshot(gpu_free=11000.0)
    p_high, t_high = select_adaptive_profile(s_high, base, headroom_mb=1536.0)
    assert t_high == ProfileTier.ADAPTIVE_FIT
    assert p_high["fit"] == "on"
    assert p_high["fit_target_mb"] == 1536
    assert p_high["gpu_layers"] is None

    # Free VRAM = 9200 -> Usable = 7664 (< 4000 min for auto-fit? No, 7664 >= 4000 so ADAPTIVE_FIT)
    # Free VRAM = 5000 -> Usable = 3464 -> Tier: MINIMAL_GPU (2000-4000)
    s_mid = _make_dummy_snapshot(gpu_free=5000.0)
    p_mid, t_mid = select_adaptive_profile(s_mid, base, headroom_mb=1536.0)
    assert t_mid == ProfileTier.MINIMAL_GPU
    assert p_mid["fit"] == "off"
    assert p_mid["gpu_layers"] == 2

    # Free VRAM = 1000 -> Usable = 0 -> Tier: CPU_FALLBACK
    s_low = _make_dummy_snapshot(gpu_free=1000.0)
    p_low, t_low = select_adaptive_profile(s_low, base, headroom_mb=1536.0)
    assert t_low == ProfileTier.CPU_FALLBACK
    assert p_low["gpu_layers"] == 0
    assert p_low["fit"] == "off"


def test_oversized_user_gpu_layers_scaled_to_adaptive_fit() -> None:
    base = {
        "id": "user-oversized",
        "model_id": "/path/to/model.gguf",
        "gpu_layers": 20,  # User hardcoded 20 layers which caused the crash!
    }
    # Free VRAM = 11000 -> Usable = 9464 (< 10000 for safe 20 layers)
    s = _make_dummy_snapshot(gpu_free=11000.0)
    p, t = select_adaptive_profile(s, base, headroom_mb=1536.0)
    # Must be scaled down to ADAPTIVE_FIT to prevent CUDA_OUT_OF_MEMORY!
    assert t == ProfileTier.ADAPTIVE_FIT
    assert p["gpu_layers"] is None
    assert p["fit"] == "on"


def test_get_fallback_tier_sequence() -> None:
    assert get_fallback_tier(ProfileTier.ADAPTIVE_FIT) == ProfileTier.BALANCED_GPU
    assert get_fallback_tier(ProfileTier.BALANCED_GPU) == ProfileTier.CONSERVATIVE_GPU
    assert get_fallback_tier(ProfileTier.CONSERVATIVE_GPU) == ProfileTier.MINIMAL_GPU
    assert get_fallback_tier(ProfileTier.MINIMAL_GPU) == ProfileTier.CPU_FALLBACK
    assert get_fallback_tier(ProfileTier.CPU_FALLBACK) is None


def test_ram_guard_validation() -> None:
    s_ok = _make_dummy_snapshot(ram_avail=25000.0)
    ok, msg = validate_ram_guard(s_ok, ProfileTier.CPU_FALLBACK)
    assert ok
    assert msg is None

    s_low_ram = _make_dummy_snapshot(ram_avail=4000.0)
    ok, msg = validate_ram_guard(s_low_ram, ProfileTier.CPU_FALLBACK)
    assert not ok
    assert "Insufficient system RAM" in (msg or "")


@pytest.mark.asyncio
async def test_fit_check_hard_admission_gate(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """UNSAFE_PROFILE_REACHES_FIRST_INFERENCE = FALSE contract.
    
    If llama.cpp emits 'failed to fit params', the admission gate MUST halt
    immediately before attempting any inference or marking ready.
    """
    model = settings.project_root / "model.gguf"
    model.write_bytes(b"test")
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(model),
        "endpoint": "http://127.0.0.1:18080",
        "startup_timeout_sec": 10,
        "health_poll_interval_sec": 0.1,
    }

    class MockStream:
        def __init__(self, lines: list[str]) -> None:
            self._lines = lines

        async def readline(self) -> bytes:
            if self._lines:
                return self._lines.pop(0).encode() + b"\n"
            await asyncio.sleep(0.05)
            return b""

    class MockProcess:
        pid = 999981
        returncode = None
        stderr = MockStream([
            "I loading model",
            "W common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 20, abort",
        ])
        stdout = MockStream([])

    async def mock_spawn(*_args: Any, **_kwargs: Any) -> MockProcess:
        return MockProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_spawn)

    with pytest.raises(LLMRuntimeError) as exc_info:
        await service._spawn_and_qualify_llm(
            service.get_active_llm_profile(),
            "dummy-llama-server",
            str(model),
            ProfileTier.ADAPTIVE_FIT,
        )

    assert exc_info.value.error_code == "FIT_CHECK_ADMISSION_FAILED"
    assert service.llm_startup["stage"] == "FIT_CHECK_BLOCKED"


@pytest.mark.asyncio
async def test_inference_probe_failure_triggers_error(
    settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify that if the model passes /health but crashes/fails during the inference probe,
    it is detected and rejected before planning starts.
    """
    model = settings.project_root / "model.gguf"
    model.write_bytes(b"test")
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(model),
        "endpoint": "http://127.0.0.1:18080",
        "startup_timeout_sec": 10,
        "health_poll_interval_sec": 0.1,
    }

    class MockStream:
        async def readline(self) -> bytes:
            await asyncio.sleep(0.05)
            return b""

    class MockProcess:
        pid = 999982
        returncode = None
        stderr = MockStream()
        stdout = MockStream()

    async def mock_spawn(*_a: Any, **_kw: Any) -> MockProcess:
        return MockProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_spawn)

    # Health returns ok, but inference probe throws CUDA OOM
    async def mock_verify(_profile: dict[str, Any], *, probe_inference: bool = False) -> None:
        if probe_inference:
            raise RuntimeError("CUDA error: out of memory during MUL_MAT")

    monkeypatch.setattr(service, "_verify_llm_connection", mock_verify)

    with pytest.raises(LLMRuntimeError) as exc_info:
        await service._spawn_and_qualify_llm(
            service.get_active_llm_profile(),
            "dummy-llama-server",
            str(model),
            ProfileTier.ADAPTIVE_FIT,
        )

    assert exc_info.value.error_code == "LLM_INFERENCE_PROBE_FAILED"


@pytest.mark.asyncio
async def test_external_processes_protected_from_termination(settings) -> None:
    """EXTERNAL processes (ComfyUI on 8188, desktop, etc.) must NEVER be killed."""
    service = RuntimeService(settings)
    service._llm_pid = None  # Service doesn't own comfy_pid

    with patch("os.kill") as mock_kill:
        await service.stop_llm_process()
        mock_kill.assert_not_called()

        await service.release_all_resources()
        mock_kill.assert_not_called()


@pytest.mark.asyncio
async def test_release_all_resources_contract(settings) -> None:
    """LLM_RELEASE_COMPLETE contract: PID cleared, state IDLE, release marked complete."""
    service = RuntimeService(settings)
    service._llm_pid = None
    res = await service.release_all_resources()
    assert res["released"] is True
    assert res["llm_release_complete"] is True
    assert service.llm_startup["cleanup"]["llm_release_complete"] is True


@pytest.mark.asyncio
async def test_soak_start_probe_release_5_cycles(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """5-cycle soak test: start -> probe -> release for 5 consecutive cycles cleanly."""
    model = settings.project_root / "model.gguf"
    model.write_bytes(b"test")
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(model),
        "endpoint": "http://127.0.0.1:18080",
        "startup_timeout_sec": 10,
        "health_poll_interval_sec": 0.05,
    }

    cycle_count = 5
    cycle_history: list[int] = []

    class MockStream:
        async def readline(self) -> bytes:
            await asyncio.sleep(0.01)
            return b""

    class MockProcess:
        def __init__(self, pid: int) -> None:
            self.pid = pid
            self.returncode = None
            self.stderr = MockStream()
            self.stdout = MockStream()

    current_pid = 70000

    async def mock_spawn(*_a: Any, **_kw: Any) -> MockProcess:
        nonlocal current_pid
        current_pid += 1
        return MockProcess(current_pid)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_spawn)

    async def mock_verify(_profile: dict[str, Any], *, probe_inference: bool = False) -> None:
        pass  # Both health and probe succeed

    monkeypatch.setattr(service, "_verify_llm_connection", mock_verify)

    for _i in range(cycle_count):
        # 1. Start and qualify
        await service._spawn_and_qualify_llm(
            service.get_active_llm_profile(),
            "dummy-llama-server",
            str(model),
            ProfileTier.ADAPTIVE_FIT,
        )
        assert service.llm_startup["stage"] == "HEALTHY"
        assert service._llm_pid is not None
        cycle_history.append(service._llm_pid)

        # 2. Release cleanly
        await service.stop_llm_process()
        assert service._llm_pid is None
        assert service._llm_proc is None

    assert len(cycle_history) == 5
    assert len(set(cycle_history)) == 5  # Each cycle had distinct clean PID


@pytest.mark.asyncio
async def test_bounded_ladder_fallback_on_oom(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the first tier fails with CUDA OOM, RuntimeService steps down the ladder and succeeds."""
    model = settings.project_root / "model.gguf"
    model.write_bytes(b"test")
    service = RuntimeService(settings)
    service.get_active_llm_profile = lambda: {
        "ownership": "APP_MANAGED",
        "model_id": str(model),
        "endpoint": "http://127.0.0.1:18080",
        "startup_timeout_sec": 10,
        "health_poll_interval_sec": 0.05,
    }

    attempts: list[str] = []

    async def mock_spawn_and_qualify(
        profile: dict[str, Any],
        executable: str,
        model_path: str,
        tier: ProfileTier,
        session: Any = None,
    ) -> None:
        attempts.append(tier.value)
        if tier == ProfileTier.ADAPTIVE_FIT:
            # Simulate CUDA OOM on first tier
            service._llm_output_tail = ["CUDA error: out of memory in ggml_cuda_compute_forward"]
            raise LLMRuntimeError(
                "LLM_PROCESS_EXITED",
                "CUDA out of memory",
                exit_code=-6,
                stderr_tail="CUDA error: out of memory",
            )
        # Second tier (BALANCED_GPU) succeeds
        service._llm_startup["stage"] = "HEALTHY"

    monkeypatch.setattr(service, "_spawn_and_qualify_llm", mock_spawn_and_qualify)
    service.capture_snapshot = AsyncMock(return_value=_make_dummy_snapshot(gpu_free=11000.0))

    await service.start_llm_process()

    assert attempts == ["ADAPTIVE_FIT", "BALANCED_GPU"]
    assert service.llm_startup["ladder_history"][0]["status"] == "FAILED"
    assert service.llm_startup["ladder_history"][0]["failure_class"] == "CUDA_OUT_OF_MEMORY"
    assert service.llm_startup["ladder_history"][1]["status"] == "SUCCESS"


@pytest.mark.asyncio
async def test_planning_to_render_handoff_releases_llm(settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Handoff contract: switching to RENDER ensures LLM process is stopped before render."""
    service = RuntimeService(settings)
    service._llm_pid = 55555

    stop_called = False

    async def mock_stop(_session: Any = None) -> None:
        nonlocal stop_called
        stop_called = True
        service._llm_pid = None

    monkeypatch.setattr(service, "stop_llm_process", mock_stop)
    monkeypatch.setattr(service, "free_comfy_memory", AsyncMock())
    monkeypatch.setattr(service, "load_comfy_models_process", AsyncMock())
    monkeypatch.setattr(service, "get_current_free_vram_mb", AsyncMock(return_value=12000))

    status = await service.switch(RuntimeMode.RENDER)
    assert stop_called is True
    assert service._llm_pid is None
    assert status.mode == RuntimeMode.RENDER

