"""LF2-R4T-F15-C: Production Expansion Reserve architecture (Strategy 3).

``Episode.target_runtime_sec`` is the real, unchanged HARD production
ceiling -- unmodified by this milestone, never overridden, never touched for
any real Episode by this milestone's own code. What changes is that
``EpisodeRuntimeAllocator.allocate`` may now be asked to plan toward a
REDUCED ``planning_target_runtime_sec`` (the hard cap minus an explicit,
author/operator-configured reserve), while
``production/dialogue_continuation.py``'s actual feasibility check continues
to compare real expansion against the unchanged hard cap. The gap between
"what the allocator plans toward" and "what is actually allowed" IS the
reserve -- real, usable runtime capacity for legitimate approved production
expansion (a legal dialogue split, a DialogueArc segment, a silent reaction
beat), never counted as consumed runtime itself.

No new database column. The reserve is configured additively inside the
existing ``Episode.settings_json`` JSON column (the same one
``runtime_geometry`` already lives in), under a new ``"runtime_policy"``
namespace, expressed in CONTINUATION-CLIP units (never a hardcoded seconds
constant) so its effective seconds cost always reflects whatever real
geometry (``story/feasibility.py::resolve_runtime_geometry``) is actually in
force for a given Episode.

Legacy/backward compatibility is absolute: an Episode with no
``settings_json["runtime_policy"]`` (every Episode that existed before this
milestone, and every new Episode until an operator explicitly configures a
reserve) resolves ``production_expansion_reserve_clip_count = 0``, which
makes ``planning_target_runtime_sec == hard_runtime_cap_sec`` exactly --
byte-identical to calling ``EpisodeRuntimeAllocator.allocate`` with no
override at all, per its own default parameter.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = "r4t-f15c-reserve-policy-v1"
RUNTIME_POLICY_SETTINGS_KEY = "runtime_policy"
RESERVE_CLIP_COUNT_SETTINGS_KEY = "production_expansion_reserve_clip_count"

# The only place a "default reserve" is decided is here, and it is 0 -- not
# a heuristic guess. The runtime-policy study (F15-BD) found no reliable
# deterministic pre-production signal exists to justify any nonzero
# automatic default; a nonzero reserve is an explicit, human/operator
# production-policy choice, never invented by this code.
DEFAULT_RESERVE_CLIP_COUNT = 0


@dataclass(frozen=True, slots=True)
class ProductionExpansionReservePolicy:
    schema_version: str
    hard_runtime_cap_sec: float
    requested_reserve_clip_count: int
    requested_reserve_sec: float
    planning_runtime_target_sec: float
    continuation_effective_duration_sec: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "hard_runtime_cap_sec": self.hard_runtime_cap_sec,
            "requested_reserve_clip_count": self.requested_reserve_clip_count,
            "requested_reserve_sec": self.requested_reserve_sec,
            "planning_runtime_target_sec": self.planning_runtime_target_sec,
            "continuation_effective_duration_sec": self.continuation_effective_duration_sec,
        }


def resolve_production_expansion_reserve_policy(
    episode: Any,
    *,
    continuation_effective_duration_sec: float,
) -> ProductionExpansionReservePolicy:
    """Pure, read-only. Reads only ``episode.target_runtime_sec`` (the real
    hard cap, never mutated) and ``episode.settings_json`` (additive JSON,
    never mutated here). ``requested_reserve_sec`` is always DERIVED from
    ``requested_reserve_clip_count * continuation_effective_duration_sec`` --
    never a hardcoded seconds constant -- so it always reflects whichever
    real runtime geometry the caller resolved (the same
    ``story/feasibility.py::resolve_runtime_geometry`` source
    ``production/dialogue_continuation.py``'s live decision already uses).
    """
    if continuation_effective_duration_sec <= 0:
        raise ValueError("WORKFLOW_RUNTIME_GEOMETRY_UNRESOLVED")

    hard_runtime_cap = float(episode.target_runtime_sec)
    settings_json = getattr(episode, "settings_json", None) or {}
    runtime_policy = dict(settings_json.get(RUNTIME_POLICY_SETTINGS_KEY) or {})
    raw_reserve = runtime_policy.get(RESERVE_CLIP_COUNT_SETTINGS_KEY, DEFAULT_RESERVE_CLIP_COUNT)
    try:
        reserve_clip_count = max(int(raw_reserve), 0)
    except (TypeError, ValueError):
        reserve_clip_count = DEFAULT_RESERVE_CLIP_COUNT

    requested_reserve_sec = reserve_clip_count * continuation_effective_duration_sec
    planning_target = max(hard_runtime_cap - requested_reserve_sec, 0.0)

    return ProductionExpansionReservePolicy(
        schema_version=SCHEMA_VERSION,
        hard_runtime_cap_sec=hard_runtime_cap,
        requested_reserve_clip_count=reserve_clip_count,
        requested_reserve_sec=round(requested_reserve_sec, 6),
        planning_runtime_target_sec=round(planning_target, 6),
        continuation_effective_duration_sec=continuation_effective_duration_sec,
    )


__all__ = [
    "DEFAULT_RESERVE_CLIP_COUNT",
    "RESERVE_CLIP_COUNT_SETTINGS_KEY",
    "RUNTIME_POLICY_SETTINGS_KEY",
    "SCHEMA_VERSION",
    "ProductionExpansionReservePolicy",
    "resolve_production_expansion_reserve_policy",
]
