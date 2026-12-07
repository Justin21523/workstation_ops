from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from h3_studio.integrations.runtime.resource_snapshot import ResourceSnapshot


class ProfileTier(str, Enum):
    ADAPTIVE_FIT = "ADAPTIVE_FIT"
    BALANCED_GPU = "BALANCED_GPU"
    CONSERVATIVE_GPU = "CONSERVATIVE_GPU"
    MINIMAL_GPU = "MINIMAL_GPU"
    CPU_FALLBACK = "CPU_FALLBACK"


DEFAULT_HEADROOM_MB = 1536.0
MIN_SYSTEM_RAM_AVAILABLE_MB = 10000.0

LADDER_ORDER = [
    ProfileTier.ADAPTIVE_FIT,
    ProfileTier.BALANCED_GPU,
    ProfileTier.CONSERVATIVE_GPU,
    ProfileTier.MINIMAL_GPU,
    ProfileTier.CPU_FALLBACK,
]

# Calibrated VRAM thresholds for tier eligibility
TIER_MIN_VRAM_MB: dict[ProfileTier, float] = {
    ProfileTier.ADAPTIVE_FIT: 4000.0,
    ProfileTier.BALANCED_GPU: 7500.0,
    ProfileTier.CONSERVATIVE_GPU: 4000.0,
    ProfileTier.MINIMAL_GPU: 2000.0,
    ProfileTier.CPU_FALLBACK: 0.0,
}


@dataclass(frozen=True, slots=True)
class TierParameters:
    tier: ProfileTier
    fit: str  # "on" or "off"
    fit_target_mb: int
    gpu_layers: int | None
    cpu_moe: int | None


TIER_PARAMS: dict[ProfileTier, TierParameters] = {
    ProfileTier.ADAPTIVE_FIT: TierParameters(
        tier=ProfileTier.ADAPTIVE_FIT,
        fit="on",
        fit_target_mb=1536,
        gpu_layers=None,
        cpu_moe=None,
    ),
    ProfileTier.BALANCED_GPU: TierParameters(
        tier=ProfileTier.BALANCED_GPU,
        fit="off",
        fit_target_mb=1536,
        gpu_layers=12,
        cpu_moe=None,
    ),
    ProfileTier.CONSERVATIVE_GPU: TierParameters(
        tier=ProfileTier.CONSERVATIVE_GPU,
        fit="off",
        fit_target_mb=1536,
        gpu_layers=6,
        cpu_moe=None,
    ),
    ProfileTier.MINIMAL_GPU: TierParameters(
        tier=ProfileTier.MINIMAL_GPU,
        fit="off",
        fit_target_mb=1536,
        gpu_layers=2,
        cpu_moe=None,
    ),
    ProfileTier.CPU_FALLBACK: TierParameters(
        tier=ProfileTier.CPU_FALLBACK,
        fit="off",
        fit_target_mb=1536,
        gpu_layers=0,
        cpu_moe=None,
    ),
}


def get_fallback_tier(current_tier: str | ProfileTier) -> ProfileTier | None:
    """Return the next fallback tier in the calibrated ladder."""
    try:
        tier_enum = ProfileTier(current_tier)
    except ValueError:
        return None
    try:
        idx = LADDER_ORDER.index(tier_enum)
        if idx + 1 < len(LADDER_ORDER):
            return LADDER_ORDER[idx + 1]
    except ValueError:
        pass
    return None


def validate_ram_guard(snapshot: ResourceSnapshot, tier: ProfileTier) -> tuple[bool, str | None]:
    """Ensure host system RAM is sufficient when model weights are placed on CPU."""
    # When offloading to CPU (especially minimal or fallback), weights reside in system RAM (~21GB model).
    # If available RAM is below critical threshold, warn or fail.
    avail_mb = snapshot.system_ram_available_mb
    if avail_mb <= 0.0:
        # Unable to read meminfo or not enforced in test
        return True, None
    if (
        tier in {ProfileTier.MINIMAL_GPU, ProfileTier.CPU_FALLBACK}
        and avail_mb < MIN_SYSTEM_RAM_AVAILABLE_MB
    ):
        return (
            False,
            f"Insufficient system RAM available ({avail_mb} MiB < required {MIN_SYSTEM_RAM_AVAILABLE_MB} MiB) "
            f"for CPU-heavy residency tier {tier.value}",
        )
    return True, None


def select_adaptive_profile(
    snapshot: ResourceSnapshot,
    base_profile: dict[str, Any],
    *,
    headroom_mb: float = DEFAULT_HEADROOM_MB,
    tier_override: str | ProfileTier | None = None,
) -> tuple[dict[str, Any], ProfileTier]:
    """Select a calibrated profile configuration based on measured system resources.
    
    If tier_override is provided, forces that tier.
    Otherwise, evaluates usable VRAM = free - headroom and picks the highest
    safe tier (defaulting to ADAPTIVE_FIT when usable VRAM >= 4000 MB).
    """
    usable_vram = snapshot.usable_vram_mb(headroom_mb)
    chosen_tier: ProfileTier

    if tier_override:
        chosen_tier = (
            tier_override
            if isinstance(tier_override, ProfileTier)
            else ProfileTier(tier_override)
        )
    else:
        # Check if user explicitly asked for specific gpu_layers in base_profile
        user_layers = base_profile.get("gpu_layers")
        if user_layers is not None and user_layers > 14 and usable_vram < 10000.0:
            # Over-budget layer request detected before launch!
            # Scale down to safe tier instead of crashing
            chosen_tier = ProfileTier.ADAPTIVE_FIT
        elif usable_vram >= TIER_MIN_VRAM_MB[ProfileTier.ADAPTIVE_FIT]:
            chosen_tier = ProfileTier.ADAPTIVE_FIT
        elif usable_vram >= TIER_MIN_VRAM_MB[ProfileTier.BALANCED_GPU]:
            chosen_tier = ProfileTier.BALANCED_GPU
        elif usable_vram >= TIER_MIN_VRAM_MB[ProfileTier.CONSERVATIVE_GPU]:
            chosen_tier = ProfileTier.CONSERVATIVE_GPU
        elif usable_vram >= TIER_MIN_VRAM_MB[ProfileTier.MINIMAL_GPU]:
            chosen_tier = ProfileTier.MINIMAL_GPU
        else:
            chosen_tier = ProfileTier.CPU_FALLBACK

    params = TIER_PARAMS[chosen_tier]
    adapted = dict(base_profile)
    adapted["fit"] = params.fit
    adapted["fit_target_mb"] = int(headroom_mb)
    adapted["gpu_layers"] = params.gpu_layers
    adapted["cpu_moe"] = params.cpu_moe
    adapted["selected_tier"] = chosen_tier.value
    adapted["usable_vram_mb"] = usable_vram

    return adapted, chosen_tier
