"""Comprehensive tests for Pre-Phase-B Remediation I:
First-Pass Planning Reliability & Dialogue Budgeting.

Verifies:
1. PREPLAN_DIALOGUE_BUDGET_SOURCE == VALIDATION_DIALOGUE_BUDGET_SOURCE
2. Timing envelope injected before LLM call
3. Luca 48-word / 3.6s real failure fixture handling (first-pass / repair / split fallback)
4. Adaptive token budget for schema re-emission
5. Truncation retry with token increase
6. Locked field preservation across repair
7. Dialogue density matrix (cases A through L)
8. Plan compile pass invariant enforcement
"""

from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import MagicMock

import pytest

from h3_studio.domain.enums import ClipStatus
from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.planning.service import (
    PlanningService,
    PlanningServiceError,
    _calculate_adaptive_repair_tokens,
    _deterministic_pre_validation_normalization,
    _preserve_locked_repair_fields,
)
from h3_studio.production.candidate_generation import (
    CandidateGenerationError,
    CandidateGenerationRequest,
    prepare_candidate_generation,
)
from h3_studio.production.contract import evaluate_production_contract
from h3_studio.production.quality_contracts import build_speech_production_envelope
from h3_studio.production.speech_contract import (
    build_dialogue_timing_budget,
    compute_available_speech_seconds,
)
from h3_studio.story.packet import build_planner_input_payload


class ScriptedMockProvider:
    """Mock LLM provider returning scripted responses with metadata."""

    def __init__(self, responses: list[LLMGenerationResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[LLMGenerationRequest] = []

    async def health(self) -> LLMHealth:
        return LLMHealth(available=True, provider="mock")

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.requests.append(request)
        if not self.responses:
            raise RuntimeError("No more scripted mock responses")
        return self.responses.pop(0)


def _make_spec_payload(
    dialogue_text: str = "Go.",
    speaker: str = "S-A",
    turns: list[dict[str, Any]] | None = None,
    purpose: str = "advance",
    beat_event_ids: list[str] | None = None,
) -> dict[str, Any]:
    if turns is None:
        turns = [{"order": 1, "speaker_key": speaker, "text": dialogue_text}] if dialogue_text else []

    speakers = list(dict.fromkeys(t["speaker_key"] for t in turns)) if turns else [speaker]
    bindings = [
        {
            "speaker_key": spk,
            "subject_index": idx + 1,
            "character_label": f"Char_{spk}",
            "picture_slot_indexes": [idx + 1],
            "audio_slot_index": idx + 1,
        }
        for idx, spk in enumerate(speakers)
    ]
    return {
        "purpose": purpose,
        "story_intent": "Move toward the archive.",
        "style": "cinematic realism",
        "continuity": "continue",
        "camera": "medium shot at eye level",
        "actions": "walk forward with determination",
        "audio": "footsteps and atmosphere",
        "ending_state": "reached the threshold",
        "bindings": bindings,
        "dialogue_turns": turns,
        "first_speaker": turns[0]["speaker_key"] if turns else None,
        "last_speaker": turns[-1]["speaker_key"] if turns else None,
        "beat_event_ids": beat_event_ids if beat_event_ids is not None else ["EVT-1"],
    }


def _make_story_packet(
    valid_speakers: tuple[str, ...] = ("S-A",),
    clip_runtime_seconds: float = 4.25,
) -> StoryPacket:
    envelope = build_speech_production_envelope(
        effective_new_footage_sec=clip_runtime_seconds,
        silent_head_sec=0.0,
        silent_tail_sec=0.0,
        speaker_keys=valid_speakers,
    ).model_dump(mode="json")

    return StoryPacket(
        episode_title="The Archive",
        act_title="Act I",
        scene_title="The Corridor",
        beat_title="Entry",
        goal="Discover the hidden chamber",
        conflict="Security protocols active",
        required_change="A significant discovery is made",
        valid_speakers=valid_speakers,
        current_beat={
            "id": "beat-1",
            "name": "Entry",
            "required_events": [{"event_id": "EVT-1", "title": "Enter the chamber"}],
            "allowed_event_ids": ["EVT-1"],
        },
        beat_execution_plan={
            "allowed_event_ids_this_clip": ["EVT-1"],
            "current_scheduled_unit": {"unit_id": "unit-1"},
        },
        speech_production_envelope=envelope,
        progress={"remaining_clip_budget": 3},
        clip_index=1,
    )


# ---------------------------------------------------------------------------
# 1. Budget Parity: Preplan == Validator
# ---------------------------------------------------------------------------


def test_preplan_dialogue_budget_matches_validation_budget():
    """Verify preplan speech envelope and validation timing use exact same formula."""
    clip_duration = 4.25
    formula_available = compute_available_speech_seconds(
        clip_duration, silent_head_sec=0.0, silent_tail_sec=0.0
    )
    assert formula_available == 3.600

    envelope = build_speech_production_envelope(
        effective_new_footage_sec=clip_duration,
        silent_head_sec=0.0,
        silent_tail_sec=0.0,
        speaker_keys=("S-A",),
    )
    assert envelope.available_speech_sec == formula_available
    assert envelope.max_dialogue_words == 9

    spec = ClipSpec.model_validate(_make_spec_payload("Quick phrase.", speaker="S-A"))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=clip_duration)
    assert timing.available_speech_sec == formula_available
    assert timing.suggested_word_budget == envelope.single_speaker_word_budget


# ---------------------------------------------------------------------------
# 2. Timing Envelope Injected Into Planner Input Payload
# ---------------------------------------------------------------------------


def test_timing_envelope_injected_into_planner_input_payload():
    """Verify planner_payload contains explicit timing constraints."""
    packet = _make_story_packet()
    payload = build_planner_input_payload(packet)

    assert "speech_production_envelope" in payload
    envelope = payload["speech_production_envelope"]
    assert envelope["available_speech_sec"] == 3.6
    assert envelope["max_dialogue_words"] == 9

    assert "dialogue_feasibility" in payload["current_clip_intent"]
    feasibility = payload["current_clip_intent"]["dialogue_feasibility"]
    assert feasibility["available_speech_seconds"] == 3.6
    assert feasibility["max_dialogue_words"] == 9


# ---------------------------------------------------------------------------
# 3. Adaptive Repair Token Budget
# ---------------------------------------------------------------------------


def test_adaptive_repair_token_calculation():
    """Verify adaptive tokens fit full ClipSpec schema re-emission."""
    # Default without usage
    assert _calculate_adaptive_repair_tokens() == 1536

    # Real Phase-B attempt 0: 1135 completion tokens -> should yield 1135 + 512 = 1647 tokens
    tokens_1135 = _calculate_adaptive_repair_tokens(original_completion_tokens=1135)
    assert tokens_1135 == 1647
    assert tokens_1135 > 1536

    # Capped at safe_max (3072)
    assert _calculate_adaptive_repair_tokens(original_completion_tokens=3500) == 3072


# ---------------------------------------------------------------------------
# 4. Locked Field Preservation Across Repair
# ---------------------------------------------------------------------------


def test_locked_repair_fields_preservation():
    """Verify immutable authority fields are preserved even if repair omits them."""
    orig_spec = ClipSpec.model_validate(
        _make_spec_payload(
            "Original text.",
            beat_event_ids=["EVT-1", "EVT-2"],
        )
    )
    object.__setattr__(orig_spec, "_dialogue_mode", "ORDINARY_DIALOGUE")
    object.__setattr__(orig_spec, "_dialogue_mode_source", "MODEL_EXPLICIT")

    # Repaired spec where LLM dropped beat_event_ids
    repaired_spec = ClipSpec.model_validate(
        _make_spec_payload("Repaired text.", beat_event_ids=[])
    )

    preserved, _diagnostics = _preserve_locked_repair_fields(repaired_spec, original_spec=orig_spec)
    assert preserved.beat_event_ids == ("EVT-1", "EVT-2")
    mode = getattr(preserved, "_dialogue_mode", None)
    source = getattr(preserved, "_dialogue_mode_source", None)
    assert mode == "ORDINARY_DIALOGUE"
    assert source == "MODEL_EXPLICIT"


# ---------------------------------------------------------------------------
# 5. Deterministic Pre-Validation Normalization
# ---------------------------------------------------------------------------


def test_deterministic_pre_validation_normalization():
    """Verify whitespace stripping and safe bounds normalization."""
    packet = _make_story_packet()
    spec = ClipSpec.model_validate(
        _make_spec_payload("   Trim me please.   ")
    )
    normalized = _deterministic_pre_validation_normalization(spec, packet)
    assert normalized.dialogue_turns[0].text == "Trim me please."


# ---------------------------------------------------------------------------
# 6. Truncation Retry Behavior
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_truncation_retry_recovers_with_increased_tokens():
    """Verify automatic truncation retry increases max_tokens by 1024 and succeeds."""
    packet = _make_story_packet()
    # 7 words fits comfortably in the speech operating envelope (occupancy > 55% and words <= 9)
    valid_content = json.dumps(_make_spec_payload("We proceed into the dark corridor now."))

    # Attempt 1: truncated (finish_reason='length')
    # Attempt 2: valid
    provider = ScriptedMockProvider(
        [
            LLMGenerationResponse(content='{"purpose": "advan', finish_reason="length", model="mock"),
            LLMGenerationResponse(content=valid_content, finish_reason="stop", model="mock"),
        ]
    )

    service = PlanningService(provider, two_stage_dialogue_planning_enabled=False)
    spec = await service.plan(packet)

    assert spec is not None
    assert len(provider.requests) == 2
    # Request 2 had +1024 tokens compared to Request 1
    assert provider.requests[1].max_tokens == (provider.requests[0].max_tokens or 1536) + 1024
    assert service.last_planning_evidence["output_truncation_retries"] == 1
    assert service.last_planning_evidence["status"] == "SUCCEEDED"
    assert service.last_planning_evidence["plan_compile_pass"] is True


@pytest.mark.asyncio
async def test_truncation_exhausted_raises_llm_output_truncated():
    """Verify exhausted truncation retries raise PlanningServiceError with LLM_OUTPUT_TRUNCATED."""
    packet = _make_story_packet()

    # Attempt 1: truncated
    # Attempt 2: truncated again
    provider = ScriptedMockProvider(
        [
            LLMGenerationResponse(content='{"truncated": true', finish_reason="length", model="mock"),
            LLMGenerationResponse(content='{"still_truncated": true', finish_reason="length", model="mock"),
        ]
    )

    service = PlanningService(provider, two_stage_dialogue_planning_enabled=False)
    with pytest.raises(PlanningServiceError) as exc_info:
        await service.plan(packet)

    assert "truncated" in str(exc_info.value).lower()
    evidence = exc_info.value.evidence
    assert evidence["status"] == "FAILED"
    assert evidence["error_code"] == "LLM_OUTPUT_TRUNCATED"
    assert evidence["output_truncation_retries"] == 1
    assert evidence["plan_compile_pass"] is False


# ---------------------------------------------------------------------------
# 7. Real Failure Fixture: Luca 48-Word Case Handled via Repair
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_luca_48_word_fixture_packed_deterministically_without_llm_repair():
    """Batch K: genuine dialogue overflow is resolved by deterministic,
    content-preserving temporal packing on the FIRST attempt -- not by
    spending a bounded-repair LLM round asking the model to shrink the
    content. This supersedes the pre-Batch-K expectation (below, renamed)
    that a repair round would be spent reshaping the line; the amendment is
    explicit that LLM repair must be reserved for schema/semantic/story-
    contract issues, and that content should be packed/carried forward
    rather than shrunk.
    """
    packet = _make_story_packet()
    luca_48_words = (
        "Luca, are you really sure this is the right way? We've been walking through "
        "these tunnels for hours and I haven't seen a single sign of anything except "
        "damp walls and crumbling stone. If you don't know where we're going, just tell "
        "me now before we get lost forever."
    )

    attempt_0_content = json.dumps(_make_spec_payload(luca_48_words))

    provider = ScriptedMockProvider(
        [
            LLMGenerationResponse(
                content=attempt_0_content,
                finish_reason="stop",
                model="mock",
                usage={"prompt_tokens": 500, "completion_tokens": 1135, "total_tokens": 1635},
            ),
        ]
    )

    service = PlanningService(provider, two_stage_dialogue_planning_enabled=False)
    spec = await service.plan(packet)

    assert spec is not None
    # Batch K: only the initial LLM call is spent -- no repair round.
    assert len(provider.requests) == 1

    # The full original 48 words survive somewhere in the ordered segment
    # plan (packed, not shrunk) -- carried forward as a continuation
    # obligation rather than being deleted or reworded by an LLM.
    split_plan = getattr(spec, "_dialogue_split_plan", None)
    assert split_plan is not None
    rejoined = " ".join(segment["text"] for segment in split_plan["segments"]).split()
    original_words = luca_48_words.split()
    assert len(rejoined) == len(original_words)

    # Evidence verification
    evidence = service.last_planning_evidence
    assert evidence["status"] == "DIALOGUE_CONTINUATION_REQUIRED"
    assert evidence["first_pass_timing_valid"] is False
    assert evidence["first_pass_schema_valid"] is True
    assert evidence["first_pass_fully_valid"] is False
    assert evidence["plan_compile_pass"] is True
    assert evidence["temporal_packing_applied"] is True
    assert evidence["content_repair_required"] is False


@pytest.mark.asyncio
async def test_luca_48_word_fixture_falls_back_to_split_plan_if_repair_fails_timing():
    """Verify over-budget dialogue falls back to dialogue split plan if bounded repair fails timing."""
    packet = _make_story_packet()
    luca_48_words = (
        "Luca, are you really sure this is the right way? We've been walking through "
        "these tunnels for hours and I haven't seen a single sign of anything except "
        "damp walls and crumbling stone. If you don't know where we're going, just tell "
        "me now before we get lost forever."
    )

    attempt_0_content = json.dumps(_make_spec_payload(luca_48_words))
    # Repair also over-budget (25 words)
    attempt_1_content = json.dumps(
        _make_spec_payload(
            "Luca, are you sure about this path? Because we have been walking for so long "
            "and there are no signs whatsoever in these tunnels."
        )
    )

    provider = ScriptedMockProvider(
        [
            LLMGenerationResponse(content=attempt_0_content, finish_reason="stop", model="mock"),
            LLMGenerationResponse(content=attempt_1_content, finish_reason="stop", model="mock"),
        ]
    )

    service = PlanningService(provider, two_stage_dialogue_planning_enabled=False)
    spec = await service.plan(packet)

    assert spec is not None
    split_plan = getattr(spec, "_dialogue_split_plan", None)
    assert split_plan is not None
    assert split_plan["segment_count"] >= 2
    assert getattr(spec, "_plan_compile_pass", False) is True

    evidence = service.last_planning_evidence
    assert evidence["status"] == "DIALOGUE_CONTINUATION_REQUIRED"
    assert evidence["plan_compile_pass"] is True
    assert evidence["first_pass_timing_valid"] is False
    assert evidence["first_pass_schema_valid"] is True


# ---------------------------------------------------------------------------
# 8. Dialogue Density Matrix (Cases A through L)
# ---------------------------------------------------------------------------


def test_matrix_case_a_single_speaker_short():
    """Case A: Single speaker 5 words within 3.6s -> PASS."""
    spec = ClipSpec.model_validate(_make_spec_payload("We must leave right now."))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.status == "PASS"


def test_matrix_case_b_single_speaker_boundary():
    """Case B: Single speaker 9 words within 3.6s -> PASS or WARNING (non-blocking)."""
    spec = ClipSpec.model_validate(_make_spec_payload("One two three four five six seven eight nine."))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.status != "BLOCK"


def test_matrix_case_c_single_speaker_over_budget():
    """Case C: Single speaker 15 words exceeds 3.6s -> BLOCK."""
    spec = ClipSpec.model_validate(
        _make_spec_payload("This is far too many words to speak in three point six seconds of footage.")
    )
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.status == "BLOCK"
    assert timing.split_required is True


def test_matrix_case_d_multi_speaker_turn_taking():
    """Case D: Multi-speaker 2 turns (4 words + 3 words) with turn gap -> PASS."""
    turns = [
        {"order": 1, "speaker_key": "S-A", "text": "Are you ready?"},
        {"order": 2, "speaker_key": "S-B", "text": "I am ready."},
    ]
    spec = ClipSpec.model_validate(_make_spec_payload(turns=turns))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.status == "PASS"


def test_matrix_case_e_multi_speaker_over_budget():
    """Case E: Multi-speaker 3 long turns exceeds multi-speaker budget -> BLOCK."""
    turns = [
        {"order": 1, "speaker_key": "S-A", "text": "Are you ready to proceed right now?"},
        {"order": 2, "speaker_key": "S-B", "text": "I need more time to prepare the key."},
        {"order": 3, "speaker_key": "S-A", "text": "We do not have any more time left."},
    ]
    spec = ClipSpec.model_validate(_make_spec_payload(turns=turns))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.status == "BLOCK"


def test_matrix_case_f_silent_clip():
    """Case F: Silent clip (0 words) -> PASS."""
    spec = ClipSpec.model_validate(_make_spec_payload(dialogue_text="", turns=[]))
    timing = build_dialogue_timing_budget(spec, effective_new_footage_sec=4.25)
    assert timing.status == "PASS"


def test_matrix_case_k_plan_compile_pass_false_blocks_candidate_preparation():
    """Case K: Candidate preparation blocks if plan_compile_pass is False."""
    mock_session = MagicMock()
    mock_clip = MagicMock()
    mock_clip.status = ClipStatus.PROMPT_READY
    mock_clip.id = uuid.uuid4()
    mock_session.get.return_value = mock_clip

    req = CandidateGenerationRequest(
        clip_id=mock_clip.id,
        workflow_profile_id=uuid.uuid4(),
        prompt="prompt",
        seed=42,
        output_prefix="out",
        latent_prefix="lat",
        references=(),
        quality_gate_json={"passed": True, "plan_compile_pass": False},
    )

    with pytest.raises(CandidateGenerationError) as exc_info:
        prepare_candidate_generation(mock_session, MagicMock(), req)

    assert "PLAN_COMPILE_PASS_FAILED" in str(exc_info.value)


def test_matrix_case_l_production_contract_blocks_when_plan_compile_pass_false():
    """Case L: evaluate_production_contract blocks when plan_compile_pass is False."""
    contract = evaluate_production_contract(
        scope={"project_id": "p", "episode_id": "e", "act_id": "a", "scene_id": "s", "beat_id": "b"},
        story_authority={},
        pacing_authority={},
        runtime_budget={},
        previous_canonical_authority={},
        actual_ending_authority={},
        environment_authority={},
        reference_authority={},
        speaker_voice_authority={},
        speech_contract={},
        clip_spec={},
        prompt_master={},
        runtime_workflow={},
        final_prompt="prompt",
        output_authority={},
        quality_gate={"passed": True, "plan_compile_pass": False},
    )
    assert contract.ready_to_render is False
    qgate_check = next(c for c in contract.checks if c.key == "QUALITY_GATE")
    assert qgate_check.status == "BLOCK"
