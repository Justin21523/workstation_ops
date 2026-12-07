"""No-render planner benchmark harness.

The harness measures the application request boundary. It never starts a
runtime, invokes ComfyUI, or changes production state.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from h3_studio.planning.context_cache import PlannerContextCache
from h3_studio.planning.schemas import StoryPacket
from h3_studio.planning.service import PlanningService


@dataclass(frozen=True, slots=True)
class PlannerBenchmarkProfile:
    name: str
    context_size: int
    output_tokens: int


DEFAULT_PLANNER_PROFILES = (
    PlannerBenchmarkProfile("qwen35b-16k-768", 16384, 768),
    PlannerBenchmarkProfile("qwen35b-24k-1024", 24576, 1024),
    PlannerBenchmarkProfile("qwen35b-32k-1536", 32768, 1536),
    PlannerBenchmarkProfile("qwen35b-64k-2048", 65536, 2048),
)


async def benchmark_planner_profiles(
    provider: Any,
    packet: StoryPacket,
    *,
    profiles: tuple[PlannerBenchmarkProfile, ...] = DEFAULT_PLANNER_PROFILES,
    samples: int = 1,
) -> list[dict[str, Any]]:
    """Run representative ClipSpec planning samples without rendering."""
    if samples < 1:
        raise ValueError("samples must be positive")
    results: list[dict[str, Any]] = []
    for profile in profiles:
        cache = PlannerContextCache()
        service = PlanningService(
            provider,
            max_repairs=0,
            context_cache=cache,
            profile_key=profile.name,
            output_tokens=profile.output_tokens,
        )
        durations: list[float] = []
        passed = 0
        for _ in range(samples):
            started = time.perf_counter()
            try:
                await service.plan(packet)
                passed += 1
            except Exception:
                pass
            durations.append((time.perf_counter() - started) * 1000)
        attempt = service.last_planning_evidence.get("attempts", [{}])[-1]
        usage = dict(attempt.get("response", {}).get("usage", {})) if isinstance(attempt, dict) else {}
        results.append(
            {
                "profile": profile.name,
                "context_size": profile.context_size,
                "output_tokens": profile.output_tokens,
                "samples": samples,
                "passed": passed,
                "pass_rate": passed / samples,
                "latency_ms": {"p50": sorted(durations)[len(durations) // 2], "worst": max(durations)},
                "prompt_tokens": usage.get("prompt_tokens"),
                "cached_tokens": usage.get("cached_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "repair_count": max(0, len(service.last_planning_evidence.get("attempts", [])) - 1),
                "cache": cache.stats(),
            }
        )
    return results
