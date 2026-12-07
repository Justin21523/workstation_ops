from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class ProcessSnapshot:
    pid: int
    name: str
    process_type: str  # "C", "G", "C+G", "UNKNOWN"
    used_memory_mb: float
    cmdline: str
    ownership: str  # "APP_MANAGED" | "EXTERNAL"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    timestamp: str
    gpu_name: str
    gpu_total_mb: float
    gpu_free_mb: float
    gpu_used_mb: float
    gpu_processes: list[ProcessSnapshot]
    system_ram_total_mb: float
    system_ram_free_mb: float
    system_ram_available_mb: float
    system_swap_total_mb: float
    system_swap_used_mb: float
    comfyui_state: dict[str, Any]
    llm_state: dict[str, Any]
    # PCI BDF of the device this snapshot describes when the caller declared
    # one (dual-GPU workstation); None when the first NVIDIA GPU was used.
    gpu_bdf: str | None = None

    def usable_vram_mb(self, headroom_mb: float = 1536.0) -> float:
        return max(0.0, round(self.gpu_free_mb - headroom_mb, 1))

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["usable_vram_mb"] = self.usable_vram_mb()
        result["gpu_processes"] = [p.to_dict() for p in self.gpu_processes]
        return result


def read_proc_cmdline(pid: int) -> str:
    """Read full commandline for process safely."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read().decode("utf-8", errors="replace")
            return raw.replace("\0", " ").strip()
    except Exception:
        return ""


def read_system_meminfo() -> dict[str, float]:
    """Read system RAM and swap metrics from /proc/meminfo in MB."""
    metrics: dict[str, float] = {
        "MemTotal": 0.0,
        "MemFree": 0.0,
        "MemAvailable": 0.0,
        "SwapTotal": 0.0,
        "SwapFree": 0.0,
    }
    meminfo_path = Path("/proc/meminfo")
    if not meminfo_path.exists():
        return metrics
    try:
        with meminfo_path.open("r", encoding="utf-8") as f:
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    if key in metrics:
                        val_str = parts[1].strip().split()[0]
                        metrics[key] = round(float(val_str) / 1024.0, 1)
    except Exception:
        pass
    return metrics


def is_pid_ancestor_or_self(target_pid: int, ancestor_pid: int) -> bool:
    """Check if ancestor_pid is in the process tree of target_pid."""
    if target_pid == ancestor_pid:
        return True
    current = target_pid
    for _ in range(16):
        try:
            with open(f"/proc/{current}/stat") as f:
                fields = f.read().split()
                ppid = int(fields[3])
                if ppid == ancestor_pid:
                    return True
                if ppid <= 1 or ppid == current:
                    return False
                current = ppid
        except Exception:
            return False
    return False


def classify_process_ownership(
    pid: int,
    app_managed_pids: set[int] | None = None,
    current_app_pid: int | None = None,
) -> str:
    """Classify process ownership as APP_MANAGED or EXTERNAL.
    
    External processes (Xorg, Desktop, ComfyUI, user browsers) must NEVER be
    classified as APP_MANAGED.
    """
    if app_managed_pids and pid in app_managed_pids:
        return "APP_MANAGED"
    if current_app_pid is not None and is_pid_ancestor_or_self(pid, current_app_pid):
        return "APP_MANAGED"
    return "EXTERNAL"


async def capture_resource_snapshot(
    *,
    app_managed_pids: set[int] | None = None,
    current_app_pid: int | None = None,
    comfyui_client: Any | None = None,
    llm_info: dict[str, Any] | None = None,
    nvidia_bdf: str | None = None,
) -> ResourceSnapshot:
    """Capture an authoritative snapshot of GPU, processes, and RAM.

    ``nvidia_bdf`` (canonical ``dddd:bb:dd.f``) selects the NVIDIA device by
    PCI identity; unset keeps the historical "first NVIDIA GPU" behaviour.
    """
    now_str = datetime.now().isoformat()
    meminfo = read_system_meminfo()
    ram_total = meminfo.get("MemTotal", 0.0)
    ram_free = meminfo.get("MemFree", 0.0)
    ram_available = meminfo.get("MemAvailable", ram_free)
    swap_total = meminfo.get("SwapTotal", 0.0)
    swap_free = meminfo.get("SwapFree", 0.0)
    swap_used = max(0.0, round(swap_total - swap_free, 1))

    # LLM state
    llm_state = dict(llm_info or {})

    # ComfyUI state
    comfy_state: dict[str, Any] = {"available": False}
    comfy_device_info: dict[str, Any] | None = None
    if comfyui_client is not None:
        try:
            health = await comfyui_client.health()
            comfy_state["available"] = health.available
            if health.devices:
                dev = health.devices[0]
                comfy_device_info = {
                    "name": dev.name,
                    "vram_total": dev.vram_total,
                    "vram_free": dev.vram_free,
                    "torch_vram_total": getattr(dev, "torch_vram_total", None),
                    "torch_vram_free": getattr(dev, "torch_vram_free", None),
                }
                comfy_state["devices"] = [comfy_device_info]
        except Exception as exc:
            comfy_state["error"] = str(exc)

    # GPU and Process inventory via nvidia-smi
    gpu_name = "UNKNOWN"
    gpu_total_mb = 0.0
    gpu_free_mb = 0.0
    gpu_used_mb = 0.0
    gpu_processes: list[ProcessSnapshot] = []

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            loop = asyncio.get_running_loop()
            raw_xml = await loop.run_in_executor(
                None,
                lambda: subprocess.check_output(
                    [nvidia_smi, "-q", "-x"],
                    timeout=5,
                    stderr=subprocess.DEVNULL,
                ).decode("utf-8", errors="replace"),
            )
            root = ET.fromstring(raw_xml)
            from h3_studio.integrations.runtime.gpu_topology import select_nvidia_gpu_element

            gpu_elem = select_nvidia_gpu_element(root, nvidia_bdf)
            if gpu_elem is not None:
                gpu_name = gpu_elem.findtext("product_name") or "NVIDIA GPU"
                fb = gpu_elem.find("fb_memory_usage")
                if fb is not None:
                    total_text = fb.findtext("total", "0 MiB").split()[0]
                    free_text = fb.findtext("free", "0 MiB").split()[0]
                    used_text = fb.findtext("used", "0 MiB").split()[0]
                    gpu_total_mb = round(float(total_text), 1)
                    gpu_free_mb = round(float(free_text), 1)
                    gpu_used_mb = round(float(used_text), 1)

                procs_elem = gpu_elem.find("processes")
                if procs_elem is not None:
                    for p in procs_elem.findall("process_info"):
                        try:
                            p_pid = int(p.findtext("pid", "0"))
                            p_name = p.findtext("process_name", "")
                            p_type = p.findtext("type", "UNKNOWN")
                            mem_str = p.findtext("used_memory", "0 MiB").split()[0]
                            mem_mb = round(float(mem_str), 1)
                            cmdline = read_proc_cmdline(p_pid)
                            ownership = classify_process_ownership(
                                p_pid,
                                app_managed_pids=app_managed_pids,
                                current_app_pid=current_app_pid or os.getpid(),
                            )
                            gpu_processes.append(
                                ProcessSnapshot(
                                    pid=p_pid,
                                    name=p_name,
                                    process_type=p_type,
                                    used_memory_mb=mem_mb,
                                    cmdline=cmdline,
                                    ownership=ownership,
                                )
                            )
                        except Exception:
                            continue
        except Exception:
            pass

    # Fallback to ComfyUI device health if nvidia-smi didn't populate GPU metrics
    if gpu_total_mb <= 0.0 and comfy_device_info is not None:
        gpu_name = comfy_device_info.get("name", "NVIDIA GPU")
        tot = int(comfy_device_info.get("vram_total") or 0)
        fr = int(comfy_device_info.get("vram_free") or 0)
        gpu_total_mb = round(tot / (1024 * 1024), 1)
        gpu_free_mb = round(fr / (1024 * 1024), 1)
        gpu_used_mb = round(max(0, tot - fr) / (1024 * 1024), 1)

    return ResourceSnapshot(
        timestamp=now_str,
        gpu_name=gpu_name,
        gpu_total_mb=gpu_total_mb,
        gpu_free_mb=gpu_free_mb,
        gpu_used_mb=gpu_used_mb,
        gpu_processes=gpu_processes,
        system_ram_total_mb=ram_total,
        system_ram_free_mb=ram_free,
        system_ram_available_mb=ram_available,
        system_swap_total_mb=swap_total,
        system_swap_used_mb=swap_used,
        comfyui_state=comfy_state,
        llm_state=llm_state,
        gpu_bdf=nvidia_bdf,
    )
