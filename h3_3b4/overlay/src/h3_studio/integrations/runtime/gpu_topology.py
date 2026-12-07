"""Explicit GPU identity and ownership for the dual-GPU workstation.

Historically H3 assumed ONE machine-global GPU: local LLM planning and
ComfyUI rendering shared it, so switching modes meant releasing one owner
before the other could run (``RuntimeController``/``RuntimeService.switch``).

The current workstation has two independent devices:

* the R9700 (PCI ``0000:05:00.0``) is owned by an EXTERNAL, persistent local
  LLM service (``qwen-local-llm.service``, ``127.0.0.1:8080``);
* the RTX 5080 (PCI ``0000:01:00.0``) is owned by ComfyUI / MiniMax H3.

Device identity is the PCI BDF, never a GPU index (indexes differ between
CUDA, Vulkan and DRM enumerations and can change).  When BOTH a LLM device
and a render device are configured and they differ, the two owners are
independent and no cross-device handoff is required or performed.  When
either is unset (every pre-existing deployment) the topology is "shared" and
the historical single-GPU handoff behaviour is preserved unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from xml.etree.ElementTree import Element

_BDF_RE = re.compile(
    r"^(?:(?P<domain>[0-9a-fA-F]{4,8}):)?(?P<bus>[0-9a-fA-F]{2}):"
    r"(?P<dev>[0-9a-fA-F]{2})\.(?P<fn>[0-7])$"
)

LLM_OWNER_EXTERNAL = "QWEN_LOCAL_LLM"
RENDER_OWNER = "COMFYUI_H3"


def normalize_bdf(value: str | None) -> str | None:
    """Return the canonical ``dddd:bb:dd.f`` form, or ``None`` when unset.

    ``nvidia-smi`` reports an eight-digit domain (``00000000:01:00.0``) while
    sysfs and ``lspci`` use four digits (``0000:01:00.0``); both normalize to
    the four-digit lowercase form.  Anything that is not a valid BDF raises
    ``ValueError`` -- an identity typo must fail loudly, never fall back to
    "some GPU".
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    match = _BDF_RE.match(text)
    if match is None:
        raise ValueError(f"GPU_BDF_INVALID: {value!r} is not a PCI BDF like 0000:01:00.0")
    domain = (match.group("domain") or "0000").lower()
    domain = domain[-4:] if len(domain) > 4 and set(domain[:-4]) <= {"0"} else domain
    return f"{domain}:{match.group('bus').lower()}:{match.group('dev').lower()}.{match.group('fn')}"


@dataclass(frozen=True, slots=True)
class GpuTopology:
    """Which physical device each owner uses (``None`` = not declared)."""

    llm_bdf: str | None = None
    render_bdf: str | None = None

    @property
    def separate_devices(self) -> bool:
        """True only when both devices are declared and are different."""
        return (
            self.llm_bdf is not None
            and self.render_bdf is not None
            and self.llm_bdf != self.render_bdf
        )

    def device_owners(self, *, llm_ownership: str) -> dict[str, str]:
        """Owner label per declared device (empty when nothing is declared)."""
        owners: dict[str, str] = {}
        if self.llm_bdf is not None:
            owners[self.llm_bdf] = (
                LLM_OWNER_EXTERNAL if llm_ownership == "EXTERNAL" else "H3_MANAGED_LLM"
            )
        if self.render_bdf is not None:
            owners.setdefault(self.render_bdf, RENDER_OWNER)
        return owners

    def to_dict(self, *, llm_ownership: str = "EXTERNAL") -> dict[str, Any]:
        return {
            "llm_bdf": self.llm_bdf,
            "render_bdf": self.render_bdf,
            "separate_devices": self.separate_devices,
            "device_owners": self.device_owners(llm_ownership=llm_ownership),
        }


def resolve_topology(
    *,
    settings: Any,
    llm_profile: dict[str, Any] | None,
    comfyui_profile: dict[str, Any] | None,
) -> GpuTopology:
    """Profile ``gpu_bdf`` wins over process-level settings; both optional."""
    llm_raw = (llm_profile or {}).get("gpu_bdf") or getattr(settings, "llm_gpu_bdf", None)
    render_raw = (comfyui_profile or {}).get("gpu_bdf") or getattr(
        settings, "comfyui_gpu_bdf", None
    )
    return GpuTopology(llm_bdf=normalize_bdf(llm_raw), render_bdf=normalize_bdf(render_raw))


def select_nvidia_gpu_element(root: Element, bdf: str | None) -> Element | None:
    """Pick the ``<gpu>`` element of ``nvidia-smi -q -x`` for a BDF.

    With ``bdf`` unset the first GPU is returned (historical behaviour).  With
    a BDF set the match is exact; if no NVIDIA device has that BDF the result
    is ``None`` so callers report "unknown" rather than mis-attributing
    another device's memory.
    """
    gpus = root.findall("gpu")
    if bdf is None:
        return gpus[0] if gpus else None
    for gpu in gpus:
        try:
            if normalize_bdf(gpu.get("id")) == bdf:
                return gpu
        except ValueError:
            continue
    return None
