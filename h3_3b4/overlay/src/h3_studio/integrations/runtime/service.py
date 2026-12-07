from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from h3_studio.core.config import AppSettings
from h3_studio.db.models import ApplicationSettings
from h3_studio.integrations.comfyui.client import ComfyUIClient
from h3_studio.integrations.llm.errors import LLMRuntimeError
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMMessage
from h3_studio.integrations.runtime.adaptive_profiles import (
    DEFAULT_HEADROOM_MB,
    ProfileTier,
    get_fallback_tier,
    select_adaptive_profile,
    validate_ram_guard,
)
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.gpu_topology import GpuTopology, resolve_topology
from h3_studio.integrations.runtime.resource_manager import RuntimeResourceManager
from h3_studio.integrations.runtime.resource_snapshot import (
    ResourceSnapshot,
    capture_resource_snapshot,
)


def is_port_open(port: int, host: str = "127.0.0.1") -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.1)
        return s.connect_ex((host, port)) == 0


@dataclass(frozen=True, slots=True)
class RuntimeStatus(Mapping[str, Any]):
    mode: RuntimeMode
    switching: bool
    active_resource: str | None
    llm_available: bool | None
    comfyui_available: bool | None
    detail: str | None = None
    gpu: dict[str, int | str | None] | None = None
    state: str | None = None
    owner: str | None = None
    transition_in_progress: bool | None = None
    last_error: str | None = None
    transition_history: list[dict[str, Any]] | None = None
    llm_pid: int | None = None
    llm_ownership: str | None = None
    comfyui_ownership: str | None = None
    llm_startup: dict[str, Any] | None = None
    resource_snapshot: dict[str, Any] | None = None
    # Dual-GPU workstation (None/empty when no device identity is declared).
    device_owners: dict[str, str] | None = None
    gpu_topology: dict[str, Any] | None = None
    llm_model: str | None = None

    def __getitem__(self, key: str) -> Any:
        try:
            return getattr(self, key)
        except AttributeError:
            raise KeyError(key) from None

    def __iter__(self) -> Iterator[str]:
        from dataclasses import fields

        return (f.name for f in fields(self))

    def __len__(self) -> int:
        from dataclasses import fields

        return len(fields(self))


def verify_process_identity(pid: int, expected_name: str) -> bool:
    """Read cmdline from /proc to safely verify the process executable identity."""
    cmdline_path = Path(f"/proc/{pid}/cmdline")
    if not cmdline_path.is_file():
        return False
    try:
        raw_bytes = cmdline_path.read_bytes().split(b"\x00")
        if not raw_bytes or not raw_bytes[0]:
            return False
        exe_name = Path(raw_bytes[0].decode("utf-8", "replace")).name
        return expected_name in exe_name
    except Exception:
        return False


def find_llama_server_processes() -> list[dict[str, Any]]:
    """Discover llama-server processes for leak/orphan diagnostics.

    This is read-only. A process is never terminated by discovery; the
    runtime state machine decides whether an unmanaged process is a blocking
    conflict before a new app-owned server is spawned.
    """
    processes: list[dict[str, Any]] = []
    proc_root = Path("/proc")
    for entry in proc_root.iterdir() if proc_root.is_dir() else ():
        if not entry.name.isdigit():
            continue
        cmdline = entry / "cmdline"
        if not cmdline.is_file():
            continue
        try:
            raw_bytes = cmdline.read_bytes().split(b"\x00")
            if not raw_bytes or not raw_bytes[0]:
                continue
            exe_name = Path(raw_bytes[0].decode("utf-8", "replace")).name
            if "llama-server" not in exe_name:
                continue
            raw = b" ".join(raw_bytes).decode("utf-8", "replace").strip()
        except OSError:
            continue
        try:
            start_time = (entry / "stat").read_text().split()[21]
        except (OSError, IndexError):
            start_time = None
        processes.append({"pid": int(entry.name), "cmdline": raw, "start_time": start_time})
    return sorted(processes, key=lambda item: int(item["pid"]))
def classify_llm_startup_failure(stderr_tail: str) -> str:
    """Classify a managed llama-server failure only from captured evidence."""
    text = stderr_tail.casefold()
    if "failed to fit params" in text or "failed to fit" in text:
        return "FIT_PARAMS_FAILED"
    if any(
        token in text
        for token in (
            "out of memory",
            "cuda out of memory",
            "cublas_status_alloc_failed",
            "cudamalloc failed",
            "failed to allocate cuda",
            "unable to allocate cuda",
            "failed to allocate compute",
            "mul_mat failed",
        )
    ):
        return "CUDA_OUT_OF_MEMORY"
    if "assert" in text or "ggml_abort" in text:
        return "GGML_ASSERT"
    if any(token in text for token in ("address already in use", "bind failed", "port")):
        return "PORT_CONFLICT"
    if any(token in text for token in ("invalid argument", "unknown option", "unrecognized option")):
        return "INVALID_RUNTIME_ARGUMENT"
    if any(token in text for token in ("failed to load model", "model file", "cannot open")):
        return "MODEL_LOAD_FAILURE"
    return "UNKNOWN_PROCESS_ABORT"


class RuntimeService:
    """Application-owned manager for Local LLM and ComfyUI runtimes."""

    def __init__(self, settings: AppSettings, session_factory: Any = None) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.resource_manager = RuntimeResourceManager()

        self._llm_proc: asyncio.subprocess.Process | None = None
        self._llm_pid: int | None = None
        self._comfy_proc: asyncio.subprocess.Process | None = None
        self._comfy_pid: int | None = None
        # Model id discovered from an EXTERNAL LLM's GET /v1/models (never guessed).
        self._discovered_llm_model: str | None = None
        self._llm_output_tail: list[str] = []
        self._llm_output_tasks: list[asyncio.Task[None]] = []
        self._llm_startup: dict[str, Any] = {
            "stage": "IDLE",
            "started_at": None,
            "healthy_at": None,
            "exit_code": None,
            "signal": None,
            "failure_class": None,
            "stderr_tail": None,
            "resource_transition": {},
            "effective_args": None,
        }

    def get_runtime_policy(self) -> dict[str, Any]:
        if self.session_factory is None:
            return {
                "release_llm_before_render": True,
                "reload_llm_after_render": False,
                "keep_comfyui_available": True,
                "release_gpu_when_paused": True,
                "idle_llm_unload_timeout_sec": 300,
                "transition_timeout_sec": 120,
                "max_transition_retries": 1,
                "min_free_vram_warning_mb": 1024,
                "llm_min_free_vram_mb": 1024,
                "llm_resource_stable_samples": 2,
                "max_simultaneous_render_jobs": 1,
                "pause_on_transition_failure": True,
            }
        try:
            with self.session_factory() as session:
                row = session.scalar(
                    select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
                )
        except SQLAlchemyError:
            # Isolated API tests may intentionally create only the domain
            # tables.  Runtime configuration must fail closed to the
            # application-owned defaults, never turn that into an LLM health
            # failure or leak a database implementation error.
            row = None
        if not row or "runtime_policy" not in row.settings_json:
            return {
                "release_llm_before_render": True,
                "reload_llm_after_render": False,
                "keep_comfyui_available": True,
                "release_gpu_when_paused": True,
                "idle_llm_unload_timeout_sec": 300,
                "transition_timeout_sec": 120,
                "max_transition_retries": 1,
                "min_free_vram_warning_mb": 1024,
                "llm_min_free_vram_mb": 1024,
                "llm_resource_stable_samples": 2,
                "max_simultaneous_render_jobs": 1,
                "pause_on_transition_failure": True,
            }
        return dict(row.settings_json["runtime_policy"])

    def get_active_llm_profile(self) -> dict[str, Any]:
        if self.session_factory is None:
            return self._builtin_llm_profile()
        try:
            with self.session_factory() as session:
                row = session.scalar(
                    select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
                )
        except SQLAlchemyError:
            row = None
        if not row:
            return self._builtin_llm_profile()
        settings = row.settings_json or {}
        profiles = settings.get("llm_profiles", [])
        active_id = settings.get("default_llm_profile_id")

        profile = next((p for p in profiles if p.get("id") == active_id), None)
        if not profile and profiles:
            profile = profiles[0]
        return profile or self._builtin_llm_profile()

    def _builtin_llm_profile(self) -> dict[str, Any]:
        return {
            "id": "h3-creative-balanced-v1",
            "name": "H3 Creative Balanced v1",
            "ownership": "APP_MANAGED",
            "endpoint": "http://127.0.0.1:8080",
            "model_id": (
                "/mnt/c/ai_models/language/llm/Qwen3.6-35B-A3B-GGUF/Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf"
            ),
            # Adaptive dynamic fit with safety headroom preserves VRAM
            # for display and CUDA context without overflowing.
            "context_size": 65536,
            "threads": 16,
            "fit": "on",
            "fit_target_mb": 1536,
            "gpu_layers": None,
            "cpu_moe": None,
            "batch_size": 512,
            "ubatch_size": 128,
            "flash_attention": True,
            "kv_cache_k": "q4_0",
            "kv_cache_v": "q4_0",
            "parallel_slots": 1,
            "timeout_sec": 120,
            "request_timeout_sec": 120,
            "startup_timeout_sec": 120,
            "health_poll_interval_sec": 2,
            "retry_count": 2,
            "residency_policy": "AUTO",
            "max_tokens": 4096,
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            "min_p": 0.0,
            "repeat_penalty": 1.0,
            # llama.cpp's slot KV reuse is safe for repeated planner prefixes;
            # the provider still sends the complete request every time.
            "cache_reuse": 256,
        }

    def get_active_comfyui_profile(self) -> dict[str, Any]:
        if self.session_factory is None:
            return self._builtin_comfyui_profile()
        with self.session_factory() as session:
            row = session.scalar(
                select(ApplicationSettings).where(ApplicationSettings.scope_key == "default")
            )
            if not row:
                return self._builtin_comfyui_profile()
            settings = row.settings_json or {}
            profiles = settings.get("comfyui_profiles", [])
            active_id = settings.get("default_comfyui_profile_id")

            profile = next((p for p in profiles if p.get("id") == active_id), None)
            if not profile and profiles:
                profile = profiles[0]
            return profile or self._builtin_comfyui_profile()

    def _builtin_comfyui_profile(self) -> dict[str, Any]:
        return {
            "id": "builtin-comfyui-external",
            "name": "ComfyUI External (Default)",
            "ownership": "EXTERNAL",
            "endpoint": "http://127.0.0.1:8188",
            "timeout_sec": 30,
            "websocket_url": "ws://127.0.0.1:8188/ws",
        }

    def gpu_topology(
        self,
        llm_profile: dict[str, Any] | None = None,
        comfyui_profile: dict[str, Any] | None = None,
    ) -> GpuTopology:
        """Declared physical-device identity (PCI BDF) of the LLM and render owners."""
        return resolve_topology(
            settings=self.settings,
            llm_profile=llm_profile if llm_profile is not None else self.get_active_llm_profile(),
            comfyui_profile=(
                comfyui_profile
                if comfyui_profile is not None
                else self.get_active_comfyui_profile()
            ),
        )

    def is_dual_gpu_external_llm(
        self,
        llm_profile: dict[str, Any] | None = None,
        comfyui_profile: dict[str, Any] | None = None,
    ) -> bool:
        """True when an EXTERNAL LLM and the render owner sit on DIFFERENT declared GPUs.

        Only then are the two owners independent: no Comfy release before
        planning, no LLM release before rendering, no global mode flip. In every
        other configuration the historical single-shared-GPU handoff applies.
        """
        profile = llm_profile if llm_profile is not None else self.get_active_llm_profile()
        if profile.get("ownership", "EXTERNAL") != "EXTERNAL":
            return False
        return self.gpu_topology(profile, comfyui_profile).separate_devices

    async def get_current_free_vram_mb(self) -> int:
        profile = self.get_active_comfyui_profile()
        endpoint = profile.get("endpoint") or self.settings.comfyui_base_url
        try:
            async with ComfyUIClient(
                endpoint,
                timeout_sec=5,
            ) as client:
                health = await client.health()
                if health.devices:
                    vram = health.devices[0].vram_free
                    return int((vram or 0) / (1024 * 1024))
        except Exception:
            pass
        return 0

    async def capture_snapshot(self) -> ResourceSnapshot:
        app_pids: set[int] = set()
        if self._llm_pid:
            app_pids.add(self._llm_pid)
        if self._comfy_pid:
            app_pids.add(self._comfy_pid)

        comfy_profile = self.get_active_comfyui_profile()
        endpoint = comfy_profile.get("endpoint") or self.settings.comfyui_base_url
        comfy_client = ComfyUIClient(endpoint, timeout_sec=5)

        llm_profile = self.get_active_llm_profile()
        llm_info = {
            "pid": self._llm_pid,
            "ownership": llm_profile.get("ownership", "EXTERNAL"),
            "stage": self._llm_startup.get("stage", "IDLE"),
            "healthy": self._llm_startup.get("stage") == "HEALTHY",
        }

        async with comfy_client:
            return await capture_resource_snapshot(
                app_managed_pids=app_pids,
                current_app_pid=os.getpid(),
                comfyui_client=comfy_client,
                llm_info=llm_info,
                nvidia_bdf=self.gpu_topology(llm_profile, comfy_profile).render_bdf,
            )

    async def get_gpu_memory_snapshot(self) -> dict[str, Any]:
        """Return measured GPU memory without treating an unavailable probe as safe."""
        try:
            snapshot = await self.capture_snapshot()
            data = snapshot.to_dict()
            if snapshot.gpu_total_mb > 0.0:
                return {
                    "device": snapshot.gpu_name,
                    "vram_total_mb": snapshot.gpu_total_mb,
                    "vram_free_mb": snapshot.gpu_free_mb,
                    "vram_used_mb": snapshot.gpu_used_mb,
                    "usable_vram_mb": snapshot.usable_vram_mb(),
                    "system_ram_total_mb": snapshot.system_ram_total_mb,
                    "system_ram_free_mb": snapshot.system_ram_free_mb,
                    "system_ram_available_mb": snapshot.system_ram_available_mb,
                    "system_swap_total_mb": snapshot.system_swap_total_mb,
                    "system_swap_used_mb": snapshot.system_swap_used_mb,
                    "sampled_at": snapshot.timestamp,
                    "processes": data["gpu_processes"],
                }
        except Exception:
            pass

        profile = self.get_active_comfyui_profile()
        endpoint = profile.get("endpoint") or self.settings.comfyui_base_url
        async with ComfyUIClient(endpoint, timeout_sec=5) as client:
            health = await client.health()
        if not health.devices:
            raise RuntimeError("GPU_RESOURCE_PROBE_UNAVAILABLE: ComfyUI reported no GPU device")
        device = health.devices[0]
        total = int(device.vram_total or 0)
        free = int(device.vram_free or 0)
        return {
            "device": device.name,
            "vram_total_mb": round(total / (1024 * 1024), 1),
            "vram_free_mb": round(free / (1024 * 1024), 1),
            "vram_used_mb": round(max(total - free, 0) / (1024 * 1024), 1),
            "usable_vram_mb": max(0.0, round((free / (1024 * 1024)) - 1536.0, 1)),
            "sampled_at": datetime.now().isoformat(),
        }

    async def _wait_for_llm_resource_ready(self, profile: dict[str, Any]) -> dict[str, Any]:
        """Wait for measured, stable free VRAM before an app-managed LLM spawn."""
        policy = self.get_runtime_policy()
        timeout_value = policy.get("transition_timeout_sec")
        timeout = float(120 if timeout_value is None else timeout_value)
        required = float(
            profile.get("min_free_vram_mb")
            or policy.get("llm_min_free_vram_mb")
            or policy.get("min_free_vram_warning_mb")
            or 1024
        )
        stable_required = max(1, int(policy.get("llm_resource_stable_samples") or 2))
        started = time.monotonic()
        samples: list[dict[str, Any]] = []
        stable_count = 0
        while time.monotonic() - started < timeout:
            try:
                snapshot = await self.get_gpu_memory_snapshot()
            except Exception as exc:
                raise LLMRuntimeError(
                    "GPU_RESOURCE_PROBE_UNAVAILABLE",
                    "Unable to prove GPU memory is safe before llama-server launch",
                    startup_stage="RESOURCE_TRANSITION",
                    stderr_tail=str(exc)[:4000],
                ) from exc
            samples.append(snapshot)
            if float(snapshot["vram_free_mb"]) >= required:
                stable_count += 1
                if stable_count >= stable_required:
                    return {
                        "required_free_vram_mb": required,
                        "stable_samples": stable_count,
                        "samples": samples[-stable_required:],
                        "ready_at": datetime.now().isoformat(),
                    }
            else:
                stable_count = 0
            poll_value = policy.get("health_poll_interval_sec")
            await asyncio.sleep(float(2 if poll_value is None else poll_value))
        last = samples[-1] if samples else None
        raise LLMRuntimeError(
            "GPU_RESOURCE_NOT_READY",
            "GPU memory did not reach the configured safe threshold before llama-server launch",
            startup_stage="RESOURCE_TRANSITION",
            stderr_tail=json.dumps({"required_free_vram_mb": required, "last": last}),
        )

    async def _verify_llm_connection(
        self, profile: dict[str, Any], *, probe_inference: bool = False
    ) -> None:
        endpoint = profile.get("endpoint") or self.settings.llm_base_url
        model_id = Path(profile.get("model_id", self.settings.llm_model_id)).name
        timeout_sec = profile.get("timeout_sec") or 5
        external = profile.get("ownership", "EXTERNAL") == "EXTERNAL"

        try:
            async with LlamaCppProvider(
                endpoint,
                model_id,
                timeout_sec=timeout_sec,
                max_retries=0,
            ) as provider:
                health = await provider.health()
                if not health.available:
                    raise RuntimeError(health.detail or "llama-server is not reachable")
                if probe_inference:
                    # Lightweight inference probe ensures forward compute buffers and CUDA graphs work
                    await provider.generate(
                        LLMGenerationRequest(
                            messages=(LLMMessage(role="user", content="ping"),),
                            max_tokens=1,
                            temperature=0.0,
                        )
                    )
        except LLMRuntimeError:
            raise
        except (RuntimeError, OSError) as exc:
            if not external:
                raise
            # An EXTERNAL LLM is owned by its own service manager: H3 reports it
            # as unavailable and never starts, stops, restarts or reconfigures it.
            raise LLMRuntimeError(
                "EXTERNAL_LLM_UNAVAILABLE",
                f"External local LLM at {endpoint} is unavailable ({exc}). "
                "H3 does not start or restart external LLM services; "
                "check the qwen-local-llm.service status.",
                startup_stage="LLM_HEALTH_WAIT",
            ) from exc
        if external:
            discovered = await self._discover_llm_model_id(endpoint, float(timeout_sec))
            if discovered:
                self._discovered_llm_model = discovered

    async def _discover_llm_model_id(self, endpoint: str, timeout_sec: float) -> str | None:
        """Read the served model id from the endpoint's ``GET /v1/models`` (never guess it)."""
        url = str(endpoint).rstrip("/").removesuffix("/v1") + "/v1/models"
        try:
            async with httpx.AsyncClient(timeout=timeout_sec) as client:
                response = await client.get(url)
            if response.status_code >= 400:
                return None
            data = response.json().get("data")
            if isinstance(data, list) and data and isinstance(data[0], dict):
                model = data[0].get("id")
                return model if isinstance(model, str) and model else None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return None

    def create_llm_provider(self, profile: dict[str, Any] | None = None) -> LlamaCppProvider:
        active = profile or self.get_active_llm_profile()
        endpoint = active.get("endpoint") or self.settings.llm_base_url
        raw_model = active.get("model_id", self.settings.llm_model_id)
        if active.get("ownership", "EXTERNAL") == "EXTERNAL" and raw_model in (None, "", "auto"):
            # External LLM: the served model id comes from its /v1/models (cached by
            # the last health check), falling back to the process-level setting.
            raw_model = self._discovered_llm_model or self.settings.llm_model_id
        model_id = Path(raw_model).name
        request_timeout = float(
            active.get("request_timeout_sec")
            or active.get("timeout_sec")
            or self.settings.llm_timeout_sec
        )
        retries_val = active.get("retry_count")
        if retries_val is None:
            retries_val = self.settings.llm_max_retries
        retries = int(retries_val) if retries_val is not None else 0
        return LlamaCppProvider(
            endpoint,
            model_id,
            timeout_sec=request_timeout,
            max_retries=retries,
            generation_defaults={
                key: active[key]
                for key in (
                    "temperature",
                    "top_p",
                    "top_k",
                    "min_p",
                    "repeat_penalty",
                    "max_tokens",
                    "context_size",
                    "reasoning_mode",
                )
                if active.get(key) is not None
            },
        )

    @property
    def llm_startup(self) -> dict[str, Any]:
        return {
            **self._llm_startup,
            "stderr_tail": "\n".join(self._llm_output_tail[-128:]) or None,
        }

    async def _drain_llm_output(self, stream: asyncio.StreamReader | None) -> None:
        if stream is None:
            return
        try:
            while True:
                line = await stream.readline()
                if not line:
                    return
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    self._llm_output_tail.append(text[-2000:])
                    del self._llm_output_tail[:-128]
                    lowered = text.lower()
                    if "failed to fit params" in lowered or "failed to fit" in lowered or (
                        "cuda error" in lowered
                        or "cudamalloc failed" in lowered
                        or "out of memory" in lowered
                    ):
                        self._llm_startup["admission_failure"] = True
                        self._llm_startup["admission_failure_reason"] = text
                    elif "loading model" in lowered:
                        self._llm_startup["stage"] = "MODEL_LOADING"
                    elif "allocat" in lowered and ("context" in lowered or "buffer" in lowered):
                        self._llm_startup["stage"] = "CONTEXT_ALLOCATING"
                    elif "binding port" in lowered or "server is listening" in lowered:
                        self._llm_startup["stage"] = "SERVER_LISTENING"
        except asyncio.CancelledError:
            raise
        except Exception:
            return

    async def _spawn_and_qualify_llm(
        self,
        profile: dict[str, Any],
        executable: str,
        model_path: str,
        tier: ProfileTier,
        session: Any = None,
    ) -> None:
        endpoint = str(profile.get("endpoint") or self.settings.llm_base_url)
        parsed_endpoint = urlparse(endpoint)
        port = profile.get("port") or parsed_endpoint.port or 8080
        args = [
            executable,
            "-m",
            model_path,
            "--port",
            str(port),
            "--ctx-size",
            str(profile.get("context_size") or 65536),
            "--ctx-checkpoints",
            "96",
            "--no-context-shift",
            "--host",
            "0.0.0.0",
            "--reasoning",
            "off",
            "--parallel",
            "1",
            "--threads",
            str(profile.get("threads") or 16),
            "--no-mmap",
            "--batch-size",
            str(profile.get("batch_size") or 512),
            "--ubatch-size",
            str(profile.get("ubatch_size") or 128),
            "--flash-attn",
            "on" if profile.get("flash_attention", True) else "off",
            "--kv-unified",
            "--cache-type-k",
            profile.get("kv_cache_k") or "q4_0",
            "--cache-type-v",
            profile.get("kv_cache_v") or "q4_0",
            "--cache-ram",
            "0",
            "--no-warmup",
            "--jinja",
        ]
        fit_opt = profile.get("fit")
        if fit_opt == "on" and profile.get("gpu_layers") is None:
            args.extend([
                "--fit",
                "on",
                "--fit-target",
                str(profile.get("fit_target_mb") or 1536),
                "--fit-ctx",
                "4096",
            ])
        else:
            if profile.get("gpu_layers") is not None:
                args.extend(["--n-gpu-layers", str(profile["gpu_layers"])])
            if profile.get("cpu_moe") is not None:
                args.extend(["--n-cpu-moe", str(profile["cpu_moe"])])
            args.extend(["--fit", "off"])

        cache_reuse = int(profile.get("cache_reuse", 256) or 0)
        if cache_reuse > 0:
            args.extend(["--cache-reuse", str(cache_reuse)])

        env = {
            **os.environ,
            "LD_LIBRARY_PATH": ":".join(
                item
                for item in (
                    "/home/justin/miniconda3/envs/ai_env/lib",
                    "/home/justin/miniconda3/envs/ai_env/targets/x86_64-linux/lib",
                    "/home/justin/miniconda3/envs/ai_env/lib/python3.10/site-packages/nvidia/cu13/lib",
                    os.environ.get("LD_LIBRARY_PATH", ""),
                )
                if item
            ),
            "OMP_WAIT_POLICY": "active",
            "GOMP_SPINCOUNT": "100000000",
        }

        proc = await asyncio.create_subprocess_exec(
            *args,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._llm_proc = proc
        self._llm_pid = proc.pid
        self._llm_output_tail = []
        self._llm_startup = {
            "stage": "PROCESS_STARTED",
            "tier": tier.value,
            "started_at": datetime.now().isoformat(),
            "healthy_at": None,
            "exit_code": None,
            "signal": None,
            "failure_class": None,
            "stderr_tail": None,
            "admission_failure": False,
            "admission_failure_reason": None,
            "resource_transition": self._llm_startup.get("resource_transition", {}),
            "effective_args": [
                "llama-server",
                *["-m", Path(model_path).name if model_path else ""],
                *args[args.index("--ctx-size") :],
            ],
        }
        self._llm_output_tasks = [
            asyncio.create_task(self._drain_llm_output(proc.stderr)),
            asyncio.create_task(self._drain_llm_output(proc.stdout)),
        ]

        timeout = float(profile.get("startup_timeout_sec") or profile.get("timeout_sec") or 120)
        poll_interval = float(profile.get("health_poll_interval_sec") or 2)
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if proc.returncode is not None:
                self._llm_startup["exit_code"] = proc.returncode
                self._llm_startup["stage"] = "PROCESS_EXITED"
                if proc.returncode < 0:
                    try:
                        self._llm_startup["signal"] = signal.Signals(-proc.returncode).name
                    except ValueError:
                        self._llm_startup["signal"] = f"SIG{-proc.returncode}"
                tail = "\n".join(self._llm_output_tail[-128:])
                self._llm_startup["failure_class"] = classify_llm_startup_failure(tail)
                raise LLMRuntimeError(
                    "LLM_PROCESS_EXITED",
                    f"llama-server exited before health became ready (code {proc.returncode})",
                    exit_code=proc.returncode,
                    stderr_tail=tail,
                    startup_stage="LLM_START",
                )

            # Fit Check Hard Admission Gate:
            # If log shows fit aborted or out of memory, do NOT proceed to inference!
            if self._llm_startup.get("admission_failure"):
                tail = "\n".join(self._llm_output_tail[-128:])
                reason = self._llm_startup.get("admission_failure_reason") or "Resource fit failure detected in output"
                self._llm_startup["failure_class"] = classify_llm_startup_failure(tail)
                self._llm_startup["stage"] = "FIT_CHECK_BLOCKED"
                raise LLMRuntimeError(
                    "FIT_CHECK_ADMISSION_FAILED",
                    f"llama-server parameter fit or memory allocation failed: {reason}",
                    stderr_tail=tail,
                    startup_stage="FIT_CHECK_GATE",
                )

            try:
                # 1. Check HTTP server health endpoint
                await self._verify_llm_connection(profile, probe_inference=False)
                # 2. Run lightweight 1-token inference probe to prove memory safety under compute
                await self._verify_llm_connection(profile, probe_inference=True)
                self._llm_startup["stage"] = "HEALTHY"
                self._llm_startup["healthy_at"] = datetime.now().isoformat()
                return
            except Exception as exc:
                tail = "\n".join(self._llm_output_tail[-128:])
                exc_text = f"{tail}\n{exc}".lower()
                fclass = classify_llm_startup_failure(exc_text)
                if fclass == "FIT_PARAMS_FAILED" or self._llm_startup.get("admission_failure"):
                    self._llm_startup["failure_class"] = "FIT_PARAMS_FAILED"
                    self._llm_startup["stage"] = "FIT_CHECK_BLOCKED"
                    raise LLMRuntimeError(
                        "FIT_CHECK_ADMISSION_FAILED",
                        f"llama-server parameter fit failed: {exc}",
                        stderr_tail=tail,
                        startup_stage="FIT_CHECK_GATE",
                    ) from exc
                if any(tok in exc_text for tok in ("out of memory", "cuda error", "mul_mat", "abort")):
                    self._llm_startup["failure_class"] = classify_llm_startup_failure(exc_text)
                    raise LLMRuntimeError(
                        "LLM_INFERENCE_PROBE_FAILED",
                        f"llama-server inference qualification probe failed: {exc}",
                        stderr_tail=tail,
                        startup_stage="INFERENCE_PROBE",
                    ) from exc

            await asyncio.sleep(poll_interval)

        tail = "\n".join(self._llm_output_tail[-128:])
        raise LLMRuntimeError(
            "LLM_HEALTH_TIMEOUT",
            f"llama-server failed to respond to health checks in {timeout:g}s",
            stderr_tail=tail,
            startup_stage="LLM_HEALTH_WAIT",
        )

    async def start_llm_process(self, session: Any = None) -> None:
        profile = self.get_active_llm_profile()
        ownership = profile.get("ownership", "EXTERNAL")

        if ownership == "EXTERNAL":
            await self._verify_llm_connection(profile, probe_inference=False)
            return

        if self._llm_pid and verify_process_identity(self._llm_pid, "llama-server"):
            try:
                await self._verify_llm_connection(profile, probe_inference=False)
                return
            except Exception:
                await self.stop_llm_process(session)

        executable = "/mnt/c/ai_tools/llama.cpp-cuda/build/bin/llama-server"
        discovered = find_llama_server_processes()
        unmanaged = [
            item for item in discovered if int(item["pid"]) != int(self._llm_pid or -1)
        ]
        if unmanaged:
            self._llm_startup["orphan_processes"] = unmanaged
            raise LLMRuntimeError(
                "LLM_ORPHAN_PROCESS_DETECTED",
                "An unmanaged llama-server process is already running; refusing a second server",
                startup_stage="LLM_START",
                stderr_tail=json.dumps(unmanaged)[:4000],
            )
        model_path = profile.get("model_id")
        if not model_path or not Path(model_path).is_file():
            raise RuntimeError(f"LLM Model file not found: {model_path}")

        # Capture snapshot for adaptive qualification
        snapshot = await self.capture_snapshot()
        self._llm_startup["resource_snapshot"] = snapshot.to_dict()

        # Adaptive profile tier selection & ladder
        policy = self.get_runtime_policy()
        headroom_mb = float(policy.get("safety_headroom_mb") or DEFAULT_HEADROOM_MB)
        current_profile, tier = select_adaptive_profile(
            snapshot, profile, headroom_mb=headroom_mb
        )

        max_ladder_attempts = 3
        ladder_history: list[dict[str, Any]] = []

        for attempt in range(max_ladder_attempts):
            ram_ok, ram_msg = validate_ram_guard(snapshot, tier)
            if not ram_ok:
                raise LLMRuntimeError(
                    "INSUFFICIENT_SYSTEM_RAM",
                    ram_msg or "Insufficient system RAM available",
                    startup_stage="RESOURCE_QUALIFICATION",
                    stderr_tail=json.dumps(snapshot.to_dict())[:4000],
                )

            try:
                await self._spawn_and_qualify_llm(
                    current_profile, executable, model_path, tier, session
                )
                ladder_history.append({"tier": tier.value, "attempt": attempt, "status": "SUCCESS"})
                self._llm_startup["ladder_history"] = ladder_history
                return
            except Exception as exc:
                tail = "\n".join(self._llm_output_tail[-128:])
                failure_class = classify_llm_startup_failure(tail)
                ladder_history.append({
                    "tier": tier.value,
                    "attempt": attempt,
                    "status": "FAILED",
                    "failure_class": failure_class,
                    "error": str(exc),
                })
                self._llm_startup["ladder_history"] = ladder_history
                await self.stop_llm_process(session)

                can_fallback = failure_class in {"CUDA_OUT_OF_MEMORY", "FIT_PARAMS_FAILED"}
                next_tier = get_fallback_tier(tier) if can_fallback else None
                if next_tier is None or attempt == max_ladder_attempts - 1:
                    if isinstance(exc, LLMRuntimeError):
                        raise exc
                    raise LLMRuntimeError(
                        "LLM_START_FAILED",
                        f"llama-server failed to start and qualify across profile ladder (last tier: {tier.value}): {exc}",
                        exit_code=self._llm_startup.get("exit_code"),
                        stderr_tail=tail,
                        startup_stage=self._llm_startup.get("stage") or "LLM_START",
                    ) from exc

                snapshot = await self.capture_snapshot()
                self._llm_startup["resource_snapshot"] = snapshot.to_dict()
                current_profile, tier = select_adaptive_profile(
                    snapshot, profile, headroom_mb=headroom_mb, tier_override=next_tier
                )

    async def stop_llm_process(self, session: Any = None) -> None:
        profile = self.get_active_llm_profile()
        ownership = profile.get("ownership", "EXTERNAL")
        if ownership == "EXTERNAL":
            return

        pid = self._llm_pid
        if not pid:
            return

        if not verify_process_identity(pid, "llama-server"):
            if self._llm_proc is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._llm_proc.wait(), timeout=5)
            if self._llm_output_tasks:
                await asyncio.gather(*self._llm_output_tasks, return_exceptions=True)
                self._llm_output_tasks = []
            self._llm_pid = None
            self._llm_proc = None
            return

        try:
            os.kill(pid, 15)
            for _ in range(25):
                await asyncio.sleep(0.2)
                if not verify_process_identity(pid, "llama-server"):
                    break
            else:
                os.kill(pid, 9)
        except Exception:
            pass
        finally:
            if self._llm_proc is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._llm_proc.wait(), timeout=5)
            for task in self._llm_output_tasks:
                task.cancel()
            if self._llm_output_tasks:
                await asyncio.gather(*self._llm_output_tasks, return_exceptions=True)
            self._llm_output_tasks = []
            self._llm_pid = None
            self._llm_proc = None

            # Verify port release
            endpoint = profile.get("endpoint") or self.settings.llm_base_url
            parsed = urlparse(str(endpoint))
            port = profile.get("port") or parsed.port or 8080
            for _ in range(20):
                if not is_port_open(port):
                    break
                await asyncio.sleep(0.1)

    async def free_comfy_memory(self, session: Any = None) -> None:
        profile = self.get_active_comfyui_profile()
        endpoint = profile.get("endpoint") or self.settings.comfyui_base_url
        async with ComfyUIClient(
            endpoint,
            timeout_sec=profile.get("timeout_sec") or 30,
        ) as client:
            # A failed release is safety-significant: callers must not start
            # the other GPU owner while ComfyUI's allocations are unknown.
            await client.free_memory()

    async def release_all_resources(self, session: Any = None) -> dict[str, Any]:
        """Best-effort terminal cleanup for success, failure and cancellation.

        Production commands can be resumed from durable state after this
        method returns. It intentionally does not alter story or render rows.
        """
        errors: list[str] = []
        before: dict[str, Any] | None = None
        after: dict[str, Any] | None = None
        with contextlib.suppress(Exception):
            before = await self.get_gpu_memory_snapshot()
        try:
            await self.stop_llm_process(session)
        except Exception as exc:
            errors.append(f"LLM_RELEASE_FAILED: {exc}")
        try:
            await self.free_comfy_memory(session)
        except Exception as exc:
            errors.append(f"COMFY_RELEASE_FAILED: {exc}")
        with contextlib.suppress(Exception):
            after = await self.get_gpu_memory_snapshot()
        release_complete = not errors and self._llm_pid is None
        # Batch K: this best-effort cleanup previously stopped the LLM
        # process and freed ComfyUI memory but never reconciled
        # ``resource_manager.state``/``.owner`` back to IDLE/NONE, so a
        # stale RENDER (or LLM) ownership label could survive a full
        # release. There is no genuine live resource left to release once
        # this point is reached, so this is a direct reconciliation, not a
        # normal ``transition_to`` lifecycle step.
        with contextlib.suppress(Exception):
            self.resource_manager.force_idle(reason="release_all_resources")
        self._llm_startup["cleanup"] = {
            "completed_at": datetime.now().isoformat(),
            "errors": errors,
            "gpu_before": before,
            "gpu_after": after,
            "llm_release_complete": release_complete,
        }
        return {
            "released": not errors,
            "errors": errors,
            "gpu_before": before,
            "gpu_after": after,
            "llm_release_complete": release_complete,
        }

    async def load_comfy_models_process(self, session: Any = None) -> None:
        profile = self.get_active_comfyui_profile()
        endpoint = profile.get("endpoint") or self.settings.comfyui_base_url
        async with ComfyUIClient(
            endpoint,
            timeout_sec=profile.get("timeout_sec") or 30,
        ) as client:
            await client.health()

    async def _switch_dual_gpu_llm(self) -> RuntimeStatus:
        """LLM readiness on a workstation whose LLM and render owners use different GPUs.

        The EXTERNAL LLM (its own service, its own device) needs no handoff:
        ComfyUI is NOT released, no model is unloaded, no process is signalled,
        and the global RENDER/LLM state is NOT flipped, so planning can run
        while a render is in flight. This only proves the external LLM is
        healthy (discovering its served model id) and records device owners.
        """
        profile = self.get_active_llm_profile()
        started = datetime.now()
        from_state = self.resource_manager.state
        error: str | None = None
        result = "SUCCESS"
        try:
            await self._verify_llm_connection(profile, probe_inference=False)
            self._llm_startup["stage"] = "HEALTHY"
            self._llm_startup["llm_healthy_at"] = datetime.now().isoformat()
        except Exception as exc:
            result = "FAILED"
            error = str(exc)
            raise
        finally:
            topology = self.gpu_topology(profile)
            self.resource_manager.set_device_owners(
                topology.device_owners(llm_ownership="EXTERNAL")
            )
            self.resource_manager.record_transition(
                from_state=from_state,
                to_state=self.resource_manager.state,
                reason="dual_gpu_external_llm_ready",
                actor="operator",
                result=result,
                duration=(datetime.now() - started).total_seconds(),
                error_summary=error,
            )
        return await self.status()

    async def switch(self, mode: RuntimeMode) -> RuntimeStatus:
        """Switch current workflow resources utilizing state-machine transitions."""
        target_state = "IDLE"
        if mode == RuntimeMode.LLM:
            target_state = "PREPARING_PLANNING"
            if self.is_dual_gpu_external_llm():
                return await self._switch_dual_gpu_llm()
        elif mode == RuntimeMode.RENDER:
            target_state = "PREPARING_RENDER"

        async def execute_transition() -> None:
            if target_state == "PREPARING_PLANNING":
                transition_started = datetime.now().isoformat()
                before: dict[str, Any] | None = None
                with contextlib.suppress(Exception):
                    before = await self.get_gpu_memory_snapshot()
                await self.free_comfy_memory()
                released_at = datetime.now().isoformat()
                profile = self.get_active_llm_profile()
                resource_evidence = {
                    "resource_transition_started_at": transition_started,
                    "comfy_release_requested_at": released_at,
                    "gpu_before": before,
                }
                app_managed = profile.get("ownership", "EXTERNAL") == "APP_MANAGED"
                # LF2-R4T-F14-B3-4V: mirrors the existing environment=="test"
                # contract already used by _active_llm_provider
                # (api/routes/planning.py) to avoid a real LlamaCppProvider
                # in tests. Without this, any test-constructed RuntimeService
                # that reaches switch(LLM) unmocked falls through to
                # _builtin_llm_profile()'s APP_MANAGED default (a real model
                # path) and spawns a genuine llama-server -- usually failing
                # fast (~15s) but occasionally succeeding and orphaning a
                # real, long-running process. Only skip when start_llm_process
                # is still the real, unmocked implementation -- a test that
                # deliberately installs its own instance-level stub (e.g.
                # test_runtime_lifecycle_r3i.py's GPU-readiness tests, which
                # assign service.start_llm_process directly) must still
                # exercise the real resource-wait/start call sequence against
                # that stub.
                start_llm_process_is_real = "start_llm_process" not in vars(self)
                skip_real_llm_process = (
                    app_managed and self.settings.environment == "test" and start_llm_process_is_real
                )
                if app_managed and not skip_real_llm_process:
                    resource_evidence["safe_state"] = await self._wait_for_llm_resource_ready(profile)
                self._llm_startup["resource_transition"] = resource_evidence
                self._llm_startup["llm_launch_started_at"] = datetime.now().isoformat()
                if not skip_real_llm_process:
                    await self.start_llm_process()
                self._llm_startup["llm_healthy_at"] = datetime.now().isoformat()
            elif target_state == "PREPARING_RENDER":
                policy = self.get_runtime_policy()
                min_vram_mb = policy.get("min_free_vram_warning_mb") or 1024
                free_vram = await self.get_current_free_vram_mb()

                # Dual-GPU workstation: the EXTERNAL LLM lives on a different device,
                # so rendering never releases it (and the VRAM check below is about
                # the render device only). Shared-GPU behaviour is unchanged.
                if not self.is_dual_gpu_external_llm() and (
                    policy.get("release_llm_before_render", True)
                    or (free_vram > 0 and free_vram < min_vram_mb)
                ):
                    await self.stop_llm_process()
                    free_vram = await self.get_current_free_vram_mb()

                if free_vram > 0 and free_vram < min_vram_mb:
                    raise RuntimeError(
                        "Not enough free GPU memory for render preparation. "
                        f"Current free: {free_vram} MiB. Required: {min_vram_mb} MiB"
                    )

                await self.load_comfy_models_process()
            else:
                await self.stop_llm_process()
                await self.free_comfy_memory()

        target_end_state = (
            "LLM_READY"
            if target_state == "PREPARING_PLANNING"
            else "COMFYUI_READY"
            if target_state == "PREPARING_RENDER"
            else "IDLE"
        )

        async def recover() -> bool:
            try:
                await self.stop_llm_process()
                await self.free_comfy_memory()
                return True
            except Exception:
                return False

        await self.resource_manager.transition_to(
            target_end_state,
            execute_transition,
            reason="switch_mode",
            actor="operator",
            recover=recover,
        )
        return await self.status()

    def reconcile_render_ownership(self, session: Any = None) -> bool:
        """Batch K: fix the false-RENDER-ownership regression.

        ``resource_manager.owner`` was observed as ``RENDER`` with no live
        RenderJob, no ComfyUI prompt, and no active GPU work -- ``owner`` is
        set purely as a side effect of which ``target_state`` string a
        caller requested (see ``switch()``/``transition_to``), never
        verified against real render work. RENDER authority must correspond
        to real authoritative render work; otherwise it is reconciled back
        to IDLE/NONE. A genuinely queued/running RenderJob is never
        disturbed.

        Returns ``True`` if a stale RENDER ownership was reconciled.
        """
        if self.resource_manager.owner != "RENDER":
            return False
        active_session = session or (self.session_factory() if self.session_factory else None)
        if active_session is None:
            return False
        owns_session = session is None
        try:
            from sqlalchemy import select

            from h3_studio.db.models import RenderJob
            from h3_studio.domain.enums import RenderJobStatus

            active_statuses = (
                RenderJobStatus.QUEUED,
                RenderJobStatus.SUBMITTED,
                RenderJobStatus.RUNNING,
            )
            live_job = active_session.scalar(
                select(RenderJob.id).where(RenderJob.status.in_(active_statuses)).limit(1)
            )
            if live_job is not None:
                return False
            self.resource_manager.force_idle(reason="reconcile_render_ownership")
            return True
        finally:
            if owns_session:
                active_session.close()

    async def status(self) -> RuntimeStatus:
        llm_available = False
        comfy_available = False
        gpu = None

        self.reconcile_render_ownership()

        llm_profile = self.get_active_llm_profile()
        comfyui_profile = self.get_active_comfyui_profile()

        try:
            await self._verify_llm_connection(llm_profile)
            llm_available = True
        except Exception:
            llm_available = False

        try:
            endpoint = comfyui_profile.get("endpoint") or self.settings.comfyui_base_url
            async with ComfyUIClient(
                endpoint,
                timeout_sec=5,
            ) as client:
                health = await client.health()
                comfy_available = True
                if health.devices:
                    device = health.devices[0]
                    gpu = {
                        "name": device.name,
                        "vram_total": device.vram_total,
                        "vram_free": device.vram_free,
                    }
        except Exception:
            comfy_available = False

        is_llm_pid_live = False
        if self._llm_pid and verify_process_identity(self._llm_pid, "llama-server"):
            is_llm_pid_live = True

        # Map current states back into backward compatible dataclass
        current_mode = RuntimeMode.IDLE
        if self.resource_manager.state in {"PREPARING_PLANNING", "LLM_READY", "PLANNING"}:
            current_mode = RuntimeMode.LLM
        elif self.resource_manager.state in {
            "PREPARING_RENDER",
            "COMFYUI_READY",
            "RENDERING",
            "QC",
        }:
            current_mode = RuntimeMode.RENDER

        snapshot_dict = None
        if hasattr(self, "_last_snapshot") and self._last_snapshot:
            snapshot_dict = self._last_snapshot.to_dict()

        llm_ownership = llm_profile.get("ownership", "EXTERNAL")
        topology = self.gpu_topology(llm_profile, comfyui_profile)
        declared = topology.llm_bdf is not None or topology.render_bdf is not None
        device_owners = topology.device_owners(llm_ownership=llm_ownership) if declared else None
        if device_owners is not None:
            self.resource_manager.set_device_owners(device_owners)

        return RuntimeStatus(
            mode=current_mode,
            switching=self.resource_manager.transition_in_progress,
            active_resource=(
                "LLM"
                if self.resource_manager.owner in {"LLM", "llama.cpp"}
                else "RENDER"
                if self.resource_manager.owner in {"RENDER", "comfyui"}
                else None
            ),
            llm_available=llm_available,
            comfyui_available=comfy_available,
            detail=self.resource_manager.last_error,
            gpu=gpu,
            state=self.resource_manager.state,
            owner=self.resource_manager.owner,
            transition_in_progress=self.resource_manager.transition_in_progress,
            last_error=self.resource_manager.last_error,
            transition_history=list(self.resource_manager.history),
            llm_pid=self._llm_pid if is_llm_pid_live else None,
            llm_ownership=llm_profile.get("ownership", "EXTERNAL"),
            comfyui_ownership=comfyui_profile.get("ownership", "EXTERNAL"),
            llm_startup=self.llm_startup,
            resource_snapshot=snapshot_dict,
            device_owners=device_owners,
            gpu_topology=topology.to_dict(llm_ownership=llm_ownership) if declared else None,
            llm_model=self._discovered_llm_model,
        )
