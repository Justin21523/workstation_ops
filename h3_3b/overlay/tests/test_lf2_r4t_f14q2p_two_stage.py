"""LF2-R4T-F14-Q2P -- two-stage (mode-first) planner unit coverage.

Fake-provider only, no real llama-server. Covers: Stage A/B schema
divergence and structural contradiction-impossibility, DialogueModeEnvelope
authority-narrowing restraint (no weak-proxy narrowing, no benchmark-label
leakage), raw-vs-echoed mode evidence separation, and the bounded
Stage-A-failure fallback to the proven single-stage path.
"""

from __future__ import annotations

import json

import pytest

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.dialogue_mode_envelope import (
    DialogueModeEnvelope,
    build_dialogue_mode_envelope,
)
from h3_studio.planning.schema_builder import (
    build_dialogue_mode_selector_schema,
    build_llm_clip_schema,
)
from h3_studio.planning.schemas import StoryPacket
from h3_studio.planning.service import PlanningService

_BASE_PROPOSAL = {
    "purpose": "p",
    "story_intent": "s",
    "style": "st",
    "continuity": "c",
    "camera": "cam",
    "actions": "a",
    "audio": "au",
    "ending_state": "e",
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


def _packet(
    *,
    valid_speakers: tuple[str, ...] = ("s1", "s2"),
    authored_dialogue_lines: tuple[dict, ...] = (),
    dramatic_unit: str = "DEVELOP",
    bridge_allowed: bool = True,
) -> StoryPacket:
    return StoryPacket(
        episode_title="Episode",
        act_title="Act",
        scene_title="Scene",
        beat_title="Beat",
        goal="reach an understanding",
        conflict="mutual mistrust",
        required_change="trust partially restored",
        valid_speakers=valid_speakers,
        authored_dialogue_lines=authored_dialogue_lines,
        beat_execution_plan={
            "dramatic_unit": dramatic_unit,
            "bridge_allowed": bridge_allowed,
            "exit_intent": "ADVANCE_CURRENT_UNIT",
            "allowed_events_this_clip": [],
        },
        production_constraints={
            "speaker_bindings": [
                {
                    "speaker_key": "s1", "subject_index": 1, "character_label": "A",
                    "picture_slot_indexes": [1], "audio_slot_index": 1,
                },
                {
                    "speaker_key": "s2", "subject_index": 2, "character_label": "B",
                    "picture_slot_indexes": [2], "audio_slot_index": 2,
                },
            ],
        },
    )


# ---------------------------------------------------------------------------
# DialogueModeEnvelope: authority-narrowing restraint (sec.2) + no leakage (sec.3)
# ---------------------------------------------------------------------------


def test_envelope_not_narrowed_by_bridge_allowed_or_dramatic_unit() -> None:
    """bridge_allowed=True, dramatic_unit=DEVELOP, no authored lines, but
    valid speakers DO exist -- must NOT narrow allowed_modes. These are the
    exact weak proxies sec.2 forbids using as authority."""
    packet = _packet(valid_speakers=("s1", "s2"), authored_dialogue_lines=(), bridge_allowed=True, dramatic_unit="DEVELOP")
    envelope = build_dialogue_mode_envelope(packet)
    assert set(envelope.allowed_modes) == {"NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC"}


def test_envelope_narrows_only_when_no_speaker_authority_and_no_dialogue_obligation() -> None:
    packet = _packet(valid_speakers=(), authored_dialogue_lines=())
    envelope = build_dialogue_mode_envelope(packet)
    assert envelope.allowed_modes == ("NO_DIALOGUE",)


def test_explicit_speech_requirement_reaches_stage_a_envelope() -> None:
    packet = _packet()
    packet = packet.model_copy(update={"speech_requirement": {"speech_requirement": "REQUIRED", "source": "BEAT_AUTHORITY", "version": 1}})
    envelope = build_dialogue_mode_envelope(packet)
    assert envelope.speech_requirement == "REQUIRED"
    assert envelope.allowed_modes == ("ORDINARY_DIALOGUE", "MULTI_TURN_ARC")


def test_envelope_not_narrowed_when_authored_obligation_exists_even_without_speakers() -> None:
    """An authoritative exact dialogue obligation alone keeps speaking modes
    available even if valid_speakers happens to be empty on this packet."""
    packet = _packet(
        valid_speakers=(),
        authored_dialogue_lines=(
            {"line_id": "L1", "speaker_key": "s1", "language": "English", "text": "One line."},
        ),
    )
    envelope = build_dialogue_mode_envelope(packet)
    assert set(envelope.allowed_modes) >= {"NO_DIALOGUE", "ORDINARY_DIALOGUE"}


def test_envelope_carries_no_benchmark_or_fixture_labels() -> None:
    """Regression: the provider-bound envelope must never contain a
    benchmark expected label, fixture category, or hidden supervision."""
    forbidden_substrings = ("expected", "label", "fixture", "category", "is_arc_appropriate", "family")
    field_names = set(DialogueModeEnvelope.model_fields.keys())
    for name in field_names:
        lowered = name.casefold()
        assert not any(token in lowered for token in forbidden_substrings), name
    packet = _packet()
    envelope = build_dialogue_mode_envelope(packet)
    dumped = json.dumps(envelope.model_dump(mode="json")).casefold()
    for token in forbidden_substrings:
        assert token not in dumped


def test_envelope_carries_no_arc_progression_fields() -> None:
    """sec.16: DialogueModeEnvelope must never be able to carry planned/
    unapproved future Arc progression -- verified structurally: no field
    name resembles Arc plan/progression data at all."""
    for name in DialogueModeEnvelope.model_fields:
        assert "arc" not in name.casefold()
        assert "progression" not in name.casefold()


# ---------------------------------------------------------------------------
# Stage A / Stage B schema divergence and structural contradiction-impossibility
# ---------------------------------------------------------------------------


def test_stage_a_schema_is_a_pure_classifier() -> None:
    schema = build_dialogue_mode_selector_schema(("NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC"))
    assert set(schema["properties"].keys()) <= {"dialogue_mode", "planning_reason_code"}
    assert schema["required"] == ["dialogue_mode"]


def test_stage_b_schema_locks_mode_and_removes_arc_for_ordinary() -> None:
    schema = build_llm_clip_schema((), ("s1", "s2"), fixed_dialogue_mode="ORDINARY_DIALOGUE")
    assert schema["properties"]["dialogue_mode"]["enum"] == ["ORDINARY_DIALOGUE"]
    assert "dialogue_arc_proposal" not in schema["properties"]


def test_stage_b_schema_requires_arc_for_multi_turn_arc() -> None:
    schema = build_llm_clip_schema((), ("s1", "s2"), fixed_dialogue_mode="MULTI_TURN_ARC")
    assert schema["properties"]["dialogue_mode"]["enum"] == ["MULTI_TURN_ARC"]
    assert "dialogue_arc_proposal" in schema["required"]
    assert schema["properties"]["dialogue_arc_proposal"] == {"$ref": "#/$defs/LLMDialogueArcProposal"}
    assert schema["$defs"]["LLMDialogueTurn"]["properties"]["speaker_key"]["enum"] == ["s1", "s2"]


# ---------------------------------------------------------------------------
# plan_two_stage: end-to-end with a fake provider
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_plan_two_stage_uses_stage_a_choice_for_stage_b_schema() -> None:
    stage_a = json.dumps({"dialogue_mode": "ORDINARY_DIALOGUE"})
    stage_b = json.dumps(
        {
            **_BASE_PROPOSAL,
            "dialogue_mode": "ORDINARY_DIALOGUE",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"}],
        }
    )
    provider = FakeProvider([stage_a, stage_b])
    service = PlanningService(provider)
    spec = await service.plan_two_stage(_packet())

    assert spec.dialogue_turns[0].text == "Why did you not tell me?"
    assert len(provider.requests) == 2
    assert provider.requests[0].json_schema != provider.requests[1].json_schema
    assert set(provider.requests[0].json_schema["properties"]["dialogue_mode"]["enum"]) == {
        "NO_DIALOGUE", "ORDINARY_DIALOGUE", "MULTI_TURN_ARC",
    }
    assert provider.requests[1].json_schema["properties"]["dialogue_mode"]["enum"] == ["ORDINARY_DIALOGUE"]
    assert "dialogue_arc_proposal" not in provider.requests[1].json_schema["properties"]

    evidence = service.last_planning_evidence
    assert evidence["architecture"] == "TWO_STAGE"
    assert evidence["stage_a_dialogue_mode"] == "ORDINARY_DIALOGUE"
    assert evidence["stage_a_mode_source"] == "MODEL_EXPLICIT"
    assert evidence["stage_b_dialogue_mode_echo"] == "ORDINARY_DIALOGUE"
    assert evidence["mode_selector_failure_count"] == 0


@pytest.mark.asyncio
async def test_plan_two_stage_multi_turn_arc_schema_requires_arc_and_speaker_enum() -> None:
    stage_a = json.dumps({"dialogue_mode": "MULTI_TURN_ARC", "planning_reason_code": "MULTI_TURN_EXCHANGE"})
    stage_b = json.dumps(
        {
            **_BASE_PROPOSAL,
            "dialogue_mode": "MULTI_TURN_ARC",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"},
                    {"order": 2, "speaker_key": "s2", "text": "I was afraid you would blame yourself."},
                ],
            },
        }
    )
    provider = FakeProvider([stage_a, stage_b])
    service = PlanningService(provider)
    spec = await service.plan_two_stage(_packet())

    assert getattr(spec, "_dialogue_mode", None) == "MULTI_TURN_ARC"
    assert provider.requests[1].json_schema["required"].__contains__("dialogue_arc_proposal")
    evidence = service.last_planning_evidence
    assert evidence["stage_a_dialogue_mode"] == "MULTI_TURN_ARC"
    assert evidence["stage_a_planning_reason_code"] == "MULTI_TURN_EXCHANGE"


@pytest.mark.asyncio
async def test_plan_two_stage_falls_back_to_single_stage_on_stage_a_failure() -> None:
    stage_a_bad = "not json"
    single_stage_good = json.dumps(
        {
            **_BASE_PROPOSAL,
            "dialogue_mode": "NO_DIALOGUE",
        }
    )
    provider = FakeProvider([stage_a_bad, single_stage_good])
    service = PlanningService(provider)
    spec = await service.plan_two_stage(_packet())

    assert getattr(spec, "_dialogue_mode", None) == "NO_DIALOGUE"
    evidence = service.last_planning_evidence
    assert evidence["architecture"] == "TWO_STAGE_FALLBACK_SINGLE_STAGE"
    assert evidence["mode_selector_failure_count"] == 1
    assert evidence["mode_selector_single_stage_fallback_count"] == 1
    assert evidence["mode_selector_fallback_success_count"] == 1


@pytest.mark.asyncio
async def test_stage_b_repair_stays_locked_to_stage_a_mode() -> None:
    """Real-Qwen A/B regression: a repair on a failed Stage B attempt must
    reuse Stage A's already-chosen mode, never reopen the free-choice
    3-value schema (which let a repair contradict itself: MULTI_TURN_ARC
    chosen, then NO_DIALOGUE with non-empty dialogue_turns on repair)."""
    stage_a = json.dumps({"dialogue_mode": "MULTI_TURN_ARC"})
    # First Stage B attempt: parses and compiles fine (no exception) but
    # fails the QUALITY gate (GENERIC_OR_MISSING_CLIP_PURPOSE) -- this is
    # what actually routes through _repair_request_with_critique, the
    # function that had lost the mode lock.
    stage_b_bad = json.dumps(
        {
            **_BASE_PROPOSAL,
            "purpose": "none",
            "dialogue_mode": "MULTI_TURN_ARC",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"},
                    {"order": 2, "speaker_key": "s2", "text": "I was afraid you would blame yourself."},
                ],
            },
        }
    )
    stage_b_repaired = json.dumps(
        {
            **_BASE_PROPOSAL,
            "dialogue_mode": "MULTI_TURN_ARC",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"}],
            "dialogue_arc_proposal": {
                "participants": ["s1", "s2"],
                "turns": [
                    {"order": 1, "speaker_key": "s1", "text": "Why did you not tell me?"},
                    {"order": 2, "speaker_key": "s2", "text": "I was afraid you would blame yourself."},
                ],
            },
        }
    )
    provider = FakeProvider([stage_a, stage_b_bad, stage_b_repaired])
    service = PlanningService(provider, max_repairs=1)
    spec = await service.plan_two_stage(_packet())

    assert len(provider.requests) == 3
    # Confirms this went through the critique/quality-gate repair path
    # (_repair_request_with_critique), not the parse-exception retry path.
    assert "invalid_clip_proposal" in provider.requests[2].messages[-1].content
    repair_schema = provider.requests[2].json_schema
    assert repair_schema["properties"]["dialogue_mode"]["enum"] == ["MULTI_TURN_ARC"]
    assert "dialogue_arc_proposal" in repair_schema["required"]
    assert getattr(spec, "_dialogue_mode", None) == "MULTI_TURN_ARC"


@pytest.mark.asyncio
async def test_plan_two_stage_does_not_override_valid_but_unpopular_stage_a_choice() -> None:
    """sec.9: a validly-chosen ORDINARY_DIALOGUE for what a benchmark might
    call an "Arc-appropriate" case must not be second-guessed or retried."""
    stage_a = json.dumps({"dialogue_mode": "ORDINARY_DIALOGUE"})
    stage_b = json.dumps(
        {
            **_BASE_PROPOSAL,
            "dialogue_mode": "ORDINARY_DIALOGUE",
            "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "One short line."}],
        }
    )
    provider = FakeProvider([stage_a, stage_b])
    service = PlanningService(provider)
    await service.plan_two_stage(_packet())
    assert len(provider.requests) == 2
