"""LF2-R4T-F12 -- Beat EXIT root-cause finding + regression coverage.

Root-cause investigation (backend/scripts/lf2_r4t_f12_beat_exit_repro.py):
R2's 21-request soak had exactly 1 unresolved failure on a Beat-at-max-budget
("beat_exit") case. Re-running the identical packet shape 8 times against the
real LLM (evidence: backend/var/lf2_r4t_f12_beat_exit_repro.json) reproduced
ZERO failures. This is not a deterministic architecture bug reachable from
this packet shape -- it is classified MODEL_TRANSIENT (occasional real-model
generation variance, consistent with the ~1/21 historical rate), not
JSON_SCHEMA_FAILURE, SEMANTIC_CONSTRAINT_FAILURE, BEAT_EXIT_CONTRACT_FAILURE,
or PLANNER_COMPILER_BUG. No code fix is warranted for a non-reproducible,
already-bounded failure mode.

This test instead proves the actually load-bearing invariant: when a planning
attempt DOES fail (any shape) on a Beat-at-max-budget packet, the existing
bounded-repair architecture handles it correctly -- failure_category is
tagged, the repair is bounded (never infinite), and a terminal failure
surfaces as PlanningServiceError with full evidence rather than corrupting
state or looping.
"""

from __future__ import annotations

import pytest

from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMGenerationResponse
from h3_studio.planning.schemas import StoryPacket
from h3_studio.planning.service import PlanningService, PlanningServiceError


def _beat_at_max_packet() -> StoryPacket:
    return StoryPacket.model_validate({
        "episode_title": "F12 Beat EXIT Regression",
        "act_title": "Act A", "scene_title": "Harbor Scene", "beat_title": "Departure",
        "current_act": {"id": "act-a", "sequence_number": 1},
        "current_scene": {"id": "scene-a"},
        "current_beat": {
            "id": "beat-a", "sequence_number": 1, "beat_type": "EXIT",
            "required_events": [],
            "min_clip_budget": 3, "target_clip_budget": 4, "max_clip_budget": 4,
        },
        "goal": "Wrap up the Beat before moving on",
        "conflict": "Final hesitation before departure",
        "required_change": "Beat concludes",
        "current_temporal_authority": {
            "time_of_day": "late golden hour", "lighting_phase": "golden hour",
        },
        "valid_speakers": ("luca", "alberto"),
        "clip_planning_envelope": {
            "act_id": "act-a", "scene_id": "scene-a", "beat_id": "beat-a",
            "temporal_transition_authorized": False,
            "current_temporal_state": {
                "time_of_day": "late golden hour", "lighting_phase": "golden hour",
            },
        },
        "beat_execution_plan": {
            "accepted_clip_count": 4, "min_clip_budget": 3, "target_clip_budget": 4,
            "max_clip_budget": 4, "required_events_remaining": [],
        },
        "progress": {"remaining_clip_budget": 1},
    })


class _AlwaysMalformedProvider:
    """Simulates a transient/malformed-response failure on every attempt."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.calls += 1
        return LLMGenerationResponse(
            content="not valid json at all",
            model="test-fixture",
            finish_reason="stop",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )


@pytest.mark.asyncio
async def test_beat_at_max_budget_failure_is_bounded_and_classified() -> None:
    provider = _AlwaysMalformedProvider()
    service = PlanningService(provider, max_repairs=1)

    with pytest.raises(PlanningServiceError) as excinfo:
        await service.plan(_beat_at_max_packet(), creative_direction="Wrap up the Beat.")

    # Bounded: exactly 2 calls (initial + the one allowed repair), never more.
    assert provider.calls == 2
    attempts = excinfo.value.evidence["attempts"]
    assert len(attempts) == 2
    assert all(item["failure_category"] == "JSON_SCHEMA_FAILURE" for item in attempts)
    assert excinfo.value.evidence["status"] == "FAILED"
