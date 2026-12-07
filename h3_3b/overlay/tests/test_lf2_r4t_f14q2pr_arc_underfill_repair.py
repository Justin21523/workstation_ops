"""LF2-R4T-F14-Q2P-R -- bounded ARC_UNDERFILL_REPAIR.

Real-Qwen holdout evidence (docs/production_runs/lf2_r4t_f14q2p_holdout60.json)
showed the dominant non-materialization cause for a Stage-A-correct
MULTI_TURN_ARC selection is a structurally valid Arc that simply fits one
Clip (12/14 non-materialized cases), not invalid structure or single-speaker
output. This covers the one bounded repair added to address it: it must
fire only for that exact case, never touch controls/ordinary/no-dialogue,
make at most one extra call, and never regress a working demotion if the
repair itself fails.
"""

from __future__ import annotations

import json

import pytest

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.schemas import StoryPacket
from h3_studio.planning.service import PlanningService

_BASE = {
    "purpose": "p", "story_intent": "s", "style": "st", "continuity": "c",
    "camera": "cam", "actions": "a", "audio": "au", "ending_state": "e",
}

_UNDERFILLED_ARC_PROPOSAL_PAYLOAD = {
    **_BASE,
    "dialogue_mode": "MULTI_TURN_ARC",
    "dialogue_turns": [
        {"order": 1, "speaker_key": "s1", "text": "Quick question."},
        {"order": 2, "speaker_key": "s2", "text": "Quick answer."},
    ],
    "dialogue_arc_proposal": {
        "participants": ["s1", "s2"],
        "turns": [
            {"order": 1, "speaker_key": "s1", "text": "Quick question."},
            {"order": 2, "speaker_key": "s2", "text": "Quick answer."},
        ],
    },
}

_ENRICHED_ARC_TURNS = [
    {"order": 1, "speaker_key": "s1", "text": "I need to say something I have been avoiding for a while, and I am sorry it took so long."},
    {"order": 2, "speaker_key": "s2", "text": "I already sense it, but go ahead and say it anyway, I am listening."},
    {"order": 3, "speaker_key": "s1", "text": "I still want you to hear it from me directly, not from someone else who was there."},
    {"order": 4, "speaker_key": "s2", "text": "Then say it plainly, and I will listen all the way through without interrupting."},
]

_ENRICHED_ARC_PROPOSAL_PAYLOAD = {
    **_BASE,
    "dialogue_mode": "MULTI_TURN_ARC",
    "dialogue_turns": [_ENRICHED_ARC_TURNS[0]],
    "dialogue_arc_proposal": {"participants": ["s1", "s2"], "turns": _ENRICHED_ARC_TURNS},
}

# LF2-R4T-F14-Q2P-R: ARC_UNDERFILL_REPAIR uses a MINIMAL schema (only
# dialogue_turns + dialogue_arc_proposal) -- the backend merges this onto
# the original Clip's unchanged fields rather than asking the model to
# reproduce them (real-Qwen evidence: reproducing everything reliably
# failed, 0/25 across two runs).
_ENRICHED_ARC_REPAIR_DELTA_PAYLOAD = {
    "dialogue_turns": [_ENRICHED_ARC_TURNS[0]],
    "dialogue_arc_proposal": {"participants": ["s1", "s2"], "turns": _ENRICHED_ARC_TURNS},
}


class FakeProvider:
    def __init__(self, contents: list[str]) -> None:
        self.contents = contents
        self.requests: list[LLMGenerationRequest] = []

    async def health(self) -> LLMHealth:
        return LLMHealth(available=True, provider="fake")

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.requests.append(request)
        return LLMGenerationResponse(content=self.contents.pop(0), model="fake")


def _packet(effective_footage_sec: float = 10.0) -> StoryPacket:
    return StoryPacket(
        episode_title="Episode", act_title="Act", scene_title="Scene", beat_title="Beat",
        goal="reach an understanding", conflict="mutual mistrust", required_change="trust restored",
        valid_speakers=("s1", "s2"),
        speech_production_envelope={"effective_new_footage_sec": effective_footage_sec},
    )


@pytest.mark.asyncio
async def test_underfill_repair_succeeds_and_swaps_in_the_enriched_arc() -> None:
    provider = FakeProvider([
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
        json.dumps(_ENRICHED_ARC_REPAIR_DELTA_PAYLOAD),
    ])
    service = PlanningService(provider, max_repairs=1)
    spec = await service.plan(_packet())

    assert len(provider.requests) == 2
    assert len(spec.dialogue_turns[0].text) > len("Quick question.")
    # Non-dialogue fields must be merged in unchanged from the original.
    assert spec.purpose == "p"
    evidence = service.last_planning_evidence
    assert evidence["arc_underfill_repair"]["status"] == "SUCCESS"
    assert evidence["dialogue_arc_evidence"]["status"] == "ACCEPTED"
    assert evidence["effective_dialogue_mode"] == "MULTI_TURN_ARC"


@pytest.mark.asyncio
async def test_underfill_repair_falls_back_safely_when_still_underfilled() -> None:
    provider = FakeProvider([
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
    ])
    service = PlanningService(provider, max_repairs=1)
    spec = await service.plan(_packet())

    assert len(provider.requests) == 2
    assert spec.dialogue_turns[0].text == "Quick question."
    evidence = service.last_planning_evidence
    assert evidence["arc_underfill_repair"]["status"] == "STILL_UNDERFILLED_OR_INVALID"
    assert evidence["dialogue_arc_evidence"]["status"] == "ARC_DEMOTED_SINGLE_CLIP"
    assert evidence["effective_dialogue_mode"] == "ORDINARY_DIALOGUE"


@pytest.mark.asyncio
async def test_underfill_repair_makes_at_most_one_extra_call() -> None:
    provider = FakeProvider([
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
    ])
    service = PlanningService(provider, max_repairs=1)
    await service.plan(_packet())
    assert len(provider.requests) == 2  # 1 initial + exactly 1 underfill repair, never more


@pytest.mark.asyncio
async def test_underfill_repair_never_fires_for_ordinary_dialogue() -> None:
    payload = {
        **_BASE, "dialogue_mode": "ORDINARY_DIALOGUE",
        "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One short line."}],
    }
    provider = FakeProvider([json.dumps(payload)])
    service = PlanningService(provider, max_repairs=1)
    await service.plan(_packet())
    assert len(provider.requests) == 1
    assert "arc_underfill_repair" not in service.last_planning_evidence


@pytest.mark.asyncio
async def test_underfill_repair_never_fires_for_no_dialogue_control() -> None:
    payload = {**_BASE, "dialogue_mode": "NO_DIALOGUE"}
    provider = FakeProvider([json.dumps(payload)])
    service = PlanningService(provider, max_repairs=1)
    await service.plan(_packet())
    assert len(provider.requests) == 1
    assert "arc_underfill_repair" not in service.last_planning_evidence


@pytest.mark.asyncio
async def test_underfill_repair_never_fires_for_genuinely_multi_clip_arc() -> None:
    """A first response that already needs >1 segment must never trigger
    the repair -- it is only for the demoted/underfilled case."""
    provider = FakeProvider([json.dumps(_ENRICHED_ARC_PROPOSAL_PAYLOAD)])
    service = PlanningService(provider, max_repairs=1)
    await service.plan(_packet())
    assert len(provider.requests) == 1
    assert "arc_underfill_repair" not in service.last_planning_evidence
    assert service.last_planning_evidence["dialogue_arc_evidence"]["status"] == "ACCEPTED"


@pytest.mark.asyncio
async def test_underfill_repair_request_schema_is_minimal() -> None:
    """The repair schema asks only for what must change -- no purpose,
    story_intent, camera, etc. -- so the model never has to reproduce the
    original Clip's other fields (real-Qwen finding: asking it to do both
    reliably failed, 0/25 across two runs)."""
    provider = FakeProvider([
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
        json.dumps(_ENRICHED_ARC_REPAIR_DELTA_PAYLOAD),
    ])
    service = PlanningService(provider, max_repairs=1)
    await service.plan(_packet())
    repair_schema = provider.requests[1].json_schema
    assert set(repair_schema["properties"].keys()) == {"dialogue_turns", "dialogue_arc_proposal"}
    assert set(repair_schema["required"]) == {"dialogue_turns", "dialogue_arc_proposal"}
    assert repair_schema["$defs"]["LLMDialogueTurn"]["properties"]["speaker_key"]["enum"] == ["s1", "s2"]


@pytest.mark.asyncio
async def test_underfill_repair_schema_bounds_dialogue_turns_to_original_segment_size() -> None:
    """LF2-R4T-F14-Q2P-R2: real-Qwen forensic evidence showed 7/7 repair
    failures were the model filling dialogue_turns (documented everywhere
    else in this contract as "this Clip's segment") with the SAME
    fully-expanded exchange it wrote into dialogue_arc_proposal.turns --
    which then always overflows this one Clip's speech-timing budget. The
    repair schema must bound dialogue_turns to the original Clip's own
    pre-repair turn count (2, from _UNDERFILLED_ARC_PROPOSAL_PAYLOAD) so
    only dialogue_arc_proposal is free to grow."""
    provider = FakeProvider([
        json.dumps(_UNDERFILLED_ARC_PROPOSAL_PAYLOAD),
        json.dumps(_ENRICHED_ARC_REPAIR_DELTA_PAYLOAD),
    ])
    service = PlanningService(provider, max_repairs=1)
    await service.plan(_packet())
    repair_schema = provider.requests[1].json_schema
    assert repair_schema["properties"]["dialogue_turns"]["maxItems"] == 2
    assert repair_schema["properties"]["dialogue_turns"]["minItems"] == 1
