"""No-render ClipSpec acceptance matrix for the deterministic planner boundary."""

from __future__ import annotations

import json

import pytest
from test_lf2_r4t_f5_contracts import _packet, _spec

from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMGenerationResponse
from h3_studio.planning.schemas import ClipSpec, DialogueTurn
from h3_studio.planning.service import PlanningService


class FrozenPlannerProvider:
    def __init__(self, content: str) -> None:
        self.content = content
        self.requests: list[LLMGenerationRequest] = []

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.requests.append(request)
        return LLMGenerationResponse(
            content=self.content,
            model="frozen-acceptance-fixture",
            finish_reason="stop",
            usage={"prompt_tokens": 100, "completion_tokens": 80},
        )


def _matrix_specs() -> list[tuple[str, ClipSpec]]:
    base = _spec()
    dialogue = base.model_copy(
        update={
            "audio": "Character A speaks one short line.",
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="speaker_a", text="I can go.", delivery=("quietly",)),
            ),
            "first_speaker": "speaker_a",
            "last_speaker": "speaker_a",
        }
    )
    transition = base.model_copy(
        update={
            "clip_mode": "TRANSITION",
            "beat_events_advanced": (),
            "emotional_goal": "Hold the emotional threshold before the next authored event.",
        }
    )
    return [
        ("early_silent_atmosphere", base),
        ("action_continuation", base.model_copy(update={"actions": "Character A takes one deliberate step toward the harbor."})),
        ("dialogue_character_a", dialogue),
        ("authorized_transition", transition),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("case,spec", _matrix_specs(), ids=lambda value: value if isinstance(value, str) else "spec")
async def test_frozen_clip_spec_matrix_passes_planner_validators(case: str, spec: ClipSpec) -> None:
    provider = FrozenPlannerProvider(spec.model_dump_json())
    planned = await PlanningService(provider, max_repairs=0).plan(_packet())

    assert planned.purpose == spec.purpose
    assert provider.requests[0].json_schema is not None
    assert "authority_manifest" in provider.requests[0].messages[-1].content

    # The provider above is intentionally deterministic; this assertion makes
    # every matrix row prove the same bounded planner boundary, not just parse
    # a ClipSpec in isolation.
    assert case
    assert json.loads(provider.requests[0].messages[-1].content)["current_beat"]["id"] == "beat-a"
