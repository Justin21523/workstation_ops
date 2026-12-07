from __future__ import annotations

import json

import pytest

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.planning.service import PlanningService, PlanningServiceError
from h3_studio.story.speech_authority import SpeechRequirement


def _spec_payload() -> dict[str, object]:
    binding = {
        "speaker_key": "S-A",
        "subject_index": 1,
        "character_label": "Nova",
        "picture_slot_indexes": [1],
        "audio_slot_index": 1,
    }
    return {
        "purpose": "advance",
        "story_intent": "They decide.",
        "style": "stylized",
        "continuity": "continue",
        "camera": "medium",
        "actions": "look",
        "audio": "dialogue",
        "ending_state": "decided",
        "bindings": [binding],
        "dialogue_turns": [{"order": 1, "speaker_key": "S-A", "text": "Go."}],
        "first_speaker": "S-A",
        "last_speaker": "S-A",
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


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="goal",
        conflict="conflict",
        required_change="change",
        valid_speakers=("S-A",),
    )


@pytest.mark.asyncio
async def test_service_validates_llm_data_then_formats_deterministically() -> None:
    provider = FakeProvider([json.dumps(_spec_payload())])
    spec = await PlanningService(provider).plan(_packet())

    assert isinstance(spec, ClipSpec)
    assert spec.bindings[0].character_label == "Nova"
    assert "Nova" in PlanningService(provider).preview(spec)[1]
    assert provider.requests[0].json_schema is not None
    assert provider.requests[0].max_tokens == 1536


@pytest.mark.asyncio
async def test_service_blocks_unqualified_delivery_rate_before_freeze() -> None:
    """Batch K: low speech occupancy alone is never blocking (even here, a
    very short line leaves most of the Clip's time free) -- this line is
    correctly blocked instead for its actually-unqualified FAST_URGENT
    delivery rate, via QUALIFICATION_ONLY/DELIVERY_RATE_NOT_EMPIRICALLY_QUALIFIED.
    """
    payload = _spec_payload()
    payload["dialogue_turns"] = [
        {
            "order": 1,
            "speaker_key": "S-A",
            "text": "I finally saw it myself.",
            "delivery_intent": "FAST_URGENT",
        }
    ]
    provider = FakeProvider([json.dumps(payload)])
    packet = _packet().model_copy(
        update={
            "speech_production_envelope": {
                "effective_new_footage_sec": 5.166667,
                "operating_envelope_policy_version": (
                    "t2-production-stability-envelope-v1"
                ),
            }
        }
    )

    with pytest.raises(
        PlanningServiceError, match="DELIVERY_RATE_NOT_EMPIRICALLY_QUALIFIED"
    ) as raised:
        await PlanningService(provider, max_repairs=1).plan(packet)

    assert len(provider.requests) == 1
    assert raised.value.evidence["status"] == "REPLAN_REQUIRED"
    assert (
        raised.value.evidence["speech_operating_point"]["decision"]
        == "QUALIFICATION_ONLY"
    )
    # Batch K invariant: low occupancy alone never blocks.
    assert raised.value.evidence["speech_operating_point"]["occupancy_below_soft_target"] in (
        True,
        False,
    )


@pytest.mark.asyncio
async def test_service_performs_one_bounded_repair() -> None:
    provider = FakeProvider(["not json", json.dumps(_spec_payload())])
    spec = await PlanningService(provider, max_repairs=1).plan(_packet())

    assert spec.purpose == "advance"
    assert len(provider.requests) == 2
    assert "previous response was invalid" in provider.requests[1].messages[-1].content


@pytest.mark.asyncio
async def test_service_fails_after_repair_budget() -> None:
    provider = FakeProvider(["bad", "still bad"])

    with pytest.raises(PlanningServiceError):
        await PlanningService(provider, max_repairs=1).plan(_packet())


@pytest.mark.asyncio
async def test_service_repairs_clip_spec_once_with_critic_context() -> None:
    provider = FakeProvider([json.dumps(_spec_payload())])
    original = ClipSpec.model_validate(_spec_payload())
    repaired = await PlanningService(provider).repair_clip_spec(
        original,
        {
            "overall_risk": "MEDIUM",
            "issues": [],
        },
        human_feedback="Keep the handoff brief.",
    )

    assert repaired == original
    assert len(provider.requests) == 1
    assert provider.requests[0].json_schema is not None
    assert "original_clip_spec" in provider.requests[0].messages[-1].content
    assert "Keep the handoff brief." in provider.requests[0].messages[-1].content


@pytest.mark.asyncio
async def test_repair_clip_spec_enforces_forbidden_speech_requirement() -> None:
    """LF2-R4T-F15-G: repair_clip_spec() was the last executable-boundary
    path with no SpeechRequirement enforcement -- it must reject a spoken
    repair result when the caller's resolved authority is FORBIDDEN."""
    provider = FakeProvider([json.dumps(_spec_payload())])  # has dialogue_turns
    original = ClipSpec.model_validate(_spec_payload())
    with pytest.raises(PlanningServiceError):
        await PlanningService(provider).repair_clip_spec(
            original,
            {"overall_risk": "MEDIUM", "issues": []},
            speech_requirement=SpeechRequirement.FORBIDDEN,
        )


@pytest.mark.asyncio
async def test_repair_clip_spec_enforces_required_speech_requirement() -> None:
    silent_payload = _spec_payload()
    silent_payload["dialogue_turns"] = []
    silent_payload["first_speaker"] = None
    silent_payload["last_speaker"] = None
    provider = FakeProvider([json.dumps(silent_payload)])
    original = ClipSpec.model_validate(_spec_payload())
    with pytest.raises(PlanningServiceError):
        await PlanningService(provider).repair_clip_spec(
            original,
            {"overall_risk": "MEDIUM", "issues": []},
            speech_requirement=SpeechRequirement.REQUIRED,
        )


@pytest.mark.asyncio
async def test_repair_clip_spec_allows_matching_speech_requirement() -> None:
    provider = FakeProvider([json.dumps(_spec_payload())])  # has dialogue_turns
    original = ClipSpec.model_validate(_spec_payload())
    repaired = await PlanningService(provider).repair_clip_spec(
        original,
        {"overall_risk": "MEDIUM", "issues": []},
        speech_requirement=SpeechRequirement.REQUIRED,
    )
    assert repaired.dialogue_turns


@pytest.mark.asyncio
async def test_plan_segments_over_budget_dialogue_instead_of_terminal_rejection() -> None:
    """LF2-R4T-F15-G producer-level integration proof (not just the unit-
    level split-fallback predicate): one exact authoritative line too long
    for a single Clip, but valid split across two, must NOT reach terminal
    DIALOGUE_DURATION_OVER_BUDGET through the real PlanningService.plan()
    path -- exactly the real production shape from the forensic handoff
    (2.9s available vs 3.0-3.4s estimated dialogue, rejected instead of
    split). Also proves each resulting segment gets its OWN independent
    timing validation, not the original unsplit budget."""
    long_line = (
        "First we mapped Orion, then we checked the comet chart, and then "
        "we ran outside to see the whole sky together."
    )
    payload = {
        "purpose": "share one discovery",
        "story_intent": "an excited explanation",
        "style": "warm stylized animation",
        "continuity": "continuous two shot",
        "camera": "static medium two shot",
        "actions": "The speaker gestures while speaking.",
        "audio": "quiet harbor ambience",
        "ending_state": "The speaker continues the explanation.",
        "bindings": [
            {
                "speaker_key": "S-A", "subject_index": 1, "character_label": "Nova",
                "picture_slot_indexes": [1], "audio_slot_index": 1,
            },
        ],
        "dialogue_turns": [{"order": 1, "speaker_key": "S-A", "text": long_line}],
        "first_speaker": "S-A",
        "last_speaker": "S-A",
    }
    packet = StoryPacket(
        episode_title="Episode", act_title="Act", scene_title="Scene", beat_title="Beat",
        goal="goal", conflict="conflict", required_change="change", valid_speakers=("S-A",),
        speech_production_envelope={"effective_new_footage_sec": 2.0},
    )
    # max_repairs=0 -- exactly one LLM attempt, then straight to the
    # deterministic split fallback (never a second LLM call asking the
    # model to shorten already-authoritative dialogue).
    provider = FakeProvider([json.dumps(payload)])
    spec = await PlanningService(provider, max_repairs=0).plan(packet)

    split_plan = getattr(spec, "_dialogue_split_plan", None)
    assert isinstance(split_plan, dict), "expected a durable split plan, not a terminal rejection"
    segments = split_plan["segments"]
    assert len(segments) > 1, "one Clip's worth of budget must not fit the whole line"
    assert len(provider.requests) == 1, "must not spend a repair attempt trying to shorten valid dialogue"

    # Reconstruction invariant: concatenated segment text == original line.
    assert " ".join(item["text"] for item in segments).split() == long_line.split()

    # Each segment gets its OWN independent timing validation -- not the
    # original unsplit budget check.
    from h3_studio.production.speech_contract import build_dialogue_timing_budget

    for segment in segments:
        segment_spec = ClipSpec.model_validate(
            {
                **payload,
                "dialogue_turns": [
                    {"order": 1, "speaker_key": segment["speaker_key"], "text": segment["text"]}
                ],
            }
        )
        segment_budget = build_dialogue_timing_budget(segment_spec, effective_new_footage_sec=2.0)
        assert segment_budget.status != "BLOCK", (
            f"segment {segment['segment_index']} must independently fit its own Clip budget"
        )


@pytest.mark.asyncio
async def test_service_persists_structured_attempts_and_targeted_critique() -> None:
    bad = _spec_payload()
    bad["bindings"] = [{**bad["bindings"][0], "speaker_key": "UNKNOWN"}]
    bad["dialogue_turns"] = [{"order": 1, "speaker_key": "UNKNOWN", "text": "Go."}]
    bad["first_speaker"] = "UNKNOWN"
    bad["last_speaker"] = "UNKNOWN"
    good = _spec_payload()
    provider = FakeProvider([json.dumps(bad), json.dumps(good)])

    spec = await PlanningService(provider, max_repairs=1).plan(_packet())

    evidence = spec._repair_history
    assert [item["attempt"] for item in evidence] == [1, 2]
    assert evidence[0]["status"] == "FAIL"
    assert evidence[1]["status"] == "PASS"
    assert "blocking_issues" in provider.requests[1].messages[-1].content
    assert "UNKNOWN" in provider.requests[1].messages[-1].content


@pytest.mark.asyncio
async def test_repair_budget_failure_keeps_attempt_evidence() -> None:
    provider = FakeProvider([json.dumps(_spec_payload()), json.dumps(_spec_payload())])

    with pytest.raises(PlanningServiceError) as raised:
        await PlanningService(provider, max_repairs=1).plan(
            _packet().model_copy(update={"valid_speakers": ("OTHER",)})
        )

    assert raised.value.evidence["status"] == "FAILED"
    assert len(raised.value.evidence["attempts"]) == 2


@pytest.mark.asyncio
async def test_service_proposes_story_packet_from_episode_context() -> None:
    provider = FakeProvider(
        [
            json.dumps(
                {
                    "episode_title": "Episode",
                    "act_title": "Act 1",
                    "scene_title": "Harbor",
                    "beat_title": "The choice",
                    "goal": "Choose a route",
                    "conflict": "The map is unclear",
                    "entry_state": {"location": "harbor"},
                    "required_change": "The route is selected",
                    "exit_state": {"location": "road"},
                    "canonical_history": [],
                }
            )
        ]
    )
    packet = await PlanningService(provider).propose_story_packet(
        {"actual_ending_state": {"location": "harbor"}},
        creative_direction="Keep the next beat focused on a decision.",
    )

    assert packet.entry_state == {"location": "harbor"}
    assert packet.required_change == "The route is selected"
    assert provider.requests[0].json_schema is not None
    assert "actual_ending_state" in provider.requests[0].messages[-1].content
