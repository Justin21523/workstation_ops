from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.integrations.llm.protocol import LLMGenerationResponse
from h3_studio.planning.benchmark import (
    PlannerBenchmarkProfile,
    benchmark_planner_profiles,
)
from h3_studio.planning.context_cache import PlannerContextCache, split_planner_payload
from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.prompt_master import PromptMaster
from h3_studio.planning.quality_gate import validate_story_identity_labels
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.production.candidate_generation import _base_clip_spec_payload
from h3_studio.production.speaker_binding import SpeakerBinding
from h3_studio.story.pacing_authority import build_beat_execution_plan


def _packet(**updates: object) -> StoryPacket:
    values: dict[str, object] = {
        "episode_title": "Episode A",
        "current_act": {"id": "act-a", "sequence_number": 1},
        "current_scene": {"id": "scene-a"},
        "current_beat": {
            "id": "beat-a",
            "sequence_number": 1,
            "required_events": [
                {"event_id": "arrive", "title": "arrives at the harbor"},
                {"event_id": "look", "title": "looks toward the village"},
            ],
        },
        "act_title": "Act A",
        "scene_title": "Scene A",
        "beat_title": "Arrival",
        "goal": "Arrive",
        "conflict": "Hesitation",
        "required_change": "Move forward",
        "valid_speakers": ("speaker-a", "speaker-b"),
        "clip_planning_envelope": {"act_id": "act-a", "scene_id": "scene-a", "beat_id": "beat-a"},
    }
    values.update(updates)
    return StoryPacket.model_validate(values)


def _proposal(**updates: object) -> LLMClipProposal:
    values: dict[str, object] = {
        "purpose": "A hesitant arrival becomes a deliberate first step",
        "story_intent": "The character chooses to move despite uncertainty.",
        "style": "stylized 3D, late golden hour",
        "continuity": "one continuous moment at the harbor",
        "camera": "a steady medium shot",
        "actions": "The character looks toward the village and takes one measured step.",
        "audio": "harbor water and stone footsteps",
        "ending_state": "The character is moving toward the village.",
        "beat_event_ids": ("arrive",),
    }
    values.update(updates)
    return LLMClipProposal.model_validate(values)


def test_llm_proposal_compiles_backend_bindings_and_event_ids() -> None:
    packet = _packet()
    executable = compile_llm_proposal(
        _proposal(),
        packet,
        authority_bindings=(
            SpeakerBinding(
                speaker_key="speaker-a",
                subject_index=1,
                character_label="Character A",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
    )
    assert executable.bindings[0].character_label == "Character A"
    assert executable.beat_events_advanced == ("arrives at the harbor",)
    assert executable.proposal_sha256 != executable.compiled_authority_hash


def test_executable_clip_spec_compiler_metadata_is_safe_at_persistence_boundary() -> None:
    """Candidate persistence must accept the backend executable projection."""
    packet = _packet()
    executable = compile_llm_proposal(
        _proposal(),
        packet,
        authority_bindings=(
            SpeakerBinding(
                speaker_key="speaker-a",
                subject_index=1,
                character_label="Character A",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
    )
    payload = executable.model_dump(mode="json")
    assert {"proposal_sha256", "compiled_authority_hash", "compiler_version"} <= payload.keys()

    base_payload = _base_clip_spec_payload(payload)
    assert "proposal_sha256" not in base_payload
    assert "compiled_authority_hash" not in base_payload
    assert "compiler_version" not in base_payload
    assert base_payload["purpose"] == executable.purpose


def test_authored_dialogue_overrides_llm_line_text() -> None:
    packet = _packet(
        authored_dialogue_lines=(
            {"line_id": "line-1", "speaker_key": "speaker-a", "text": "The authored line."},
        )
    )
    proposal = _proposal(
        dialogue_turns=(
            {"order": 1, "speaker_key": "speaker-a", "text": "An invented line."},
        )
    )
    executable = compile_llm_proposal(proposal, packet)
    assert executable.dialogue_turns[0].text == "The authored line."


def test_planner_cache_invalidates_story_memory_and_canonical_context() -> None:
    cache = PlannerContextCache()
    first = split_planner_payload(
        {"contract": "v1", "episode_authority": {"title": "A"}, "creative_authority": {}, "output_rules": {}, "canonical_reality": {"memory": 1}},
        cache=cache,
    )
    second = split_planner_payload(
        {"contract": "v1", "episode_authority": {"title": "A"}, "creative_authority": {}, "output_rules": {}, "canonical_reality": {"memory": 2}},
        cache=cache,
    )
    assert first.key != second.key
    assert cache.stats()["misses"] == 2


def test_planner_cache_reuses_authority_prefix_for_transient_clip_counters() -> None:
    cache = PlannerContextCache()
    base = {
        "contract": "v1",
        "episode_authority": {"title": "A"},
        "creative_authority": {},
        "output_rules": {},
        "current_beat": {"id": "beat-a", "title": "Arrival"},
        "canonical_reality": {"story_memory": {"fact": "known"}},
        "clip_index": 1,
        "beat_progress": {"accepted_clip_count": 0},
    }
    first = split_planner_payload(base, cache=cache)
    second = split_planner_payload(
        {**base, "clip_index": 2, "beat_progress": {"accepted_clip_count": 1}},
        cache=cache,
    )
    assert first.key == second.key
    assert cache.stats()["hits"] == 1


def test_story_identity_gate_allows_normal_beat_vocabulary() -> None:
    packet = _packet(
        current_beat={
            "id": "beat-a",
            "sequence_number": 1,
            "title": "Too Much to Say",
            "required_events": [{"event_id": "arrive", "title": "arrives"}],
        }
    )
    proposal = _proposal(
        purpose="The reunion beat stays warm while one reaction lands late.",
        story_intent="The first dramatic unit lets the character keep talking.",
    )
    compiled = compile_llm_proposal(proposal, packet)
    assert validate_story_identity_labels(compiled, packet) == []


def test_story_identity_gate_blocks_explicit_authority_spoofing() -> None:
    packet = _packet()
    proposal = _proposal(purpose="Execute Beat 1 before moving to the next Beat.")
    compiled = compile_llm_proposal(proposal, packet)
    errors = validate_story_identity_labels(compiled, packet)
    assert errors and "STORY_POSITION_AUTHORITY_MISMATCH" in errors[0]


def test_llm_dialogue_output_is_bounded_before_compilation() -> None:
    with pytest.raises(ValidationError):
        LLMClipProposal(
            purpose="A concrete purpose",
            story_intent="A concrete intent",
            style="stable style",
            continuity="stable continuity",
            camera="medium shot",
            actions="one action",
            audio="ambience",
            ending_state="structured ending",
            dialogue_turns=(
                {
                    "order": 1,
                    "speaker_key": "speaker-a",
                    "text": "x" * 241,
                },
            ),
        )


def test_beat_plan_exposes_stable_structured_event_records() -> None:
    beat = type(
        "BeatFixture",
        (),
        {
            "id": "beat-a",
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
            "required_events_json": [
                {"event_id": "event-arrive", "title": "arrives"},
                {"event_id": "event-look", "title": "looks toward town"},
            ],
        },
    )()
    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=0,
        actual_events=(),
    )
    assert plan.required_event_records[0]["event_id"] == "event-arrive"
    assert plan.allowed_events_this_clip == ("arrives",)


def test_beat_schedule_advances_to_next_unsatisfied_event() -> None:
    beat = type(
        "BeatFixture",
        (),
        {
            "id": "beat-a",
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
            "required_events_json": [
                {"event_id": "event-arrive", "title": "arrives"},
                {"event_id": "event-look", "title": "looks toward town"},
            ],
        },
    )()
    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=1,
        actual_events=("event-arrive",),
    )
    assert plan.required_event_ids_satisfied == ("event-arrive",)
    assert plan.allowed_event_ids_this_clip == ("event-look",)
    assert plan.dramatic_unit == "DEVELOP"
    assert plan.exit_intent == "HOLD_UNTIL_MINIMUM"


def test_compact_mismatched_beat_id_is_not_creative_text() -> None:
    packet = _packet(
        current_beat={
            "id": "B02",
            "sequence_number": 2,
            "title": "Arrival",
            "required_events": [],
        }
    )
    proposal = _proposal(
        purpose="B01 First Sight of Home: Luca looks toward town",
        beat_event_ids=(),
        beat_events_advanced=(),
    )
    spec = compile_llm_proposal(proposal, packet)
    errors = validate_story_identity_labels(spec, packet)
    assert any("STORY_POSITION_AUTHORITY_MISMATCH" in error for error in errors)


@pytest.mark.asyncio
async def test_no_render_planner_profiles_report_latency_and_cache_attribution() -> None:
    class FrozenProvider:
        async def generate(self, _request: object) -> LLMGenerationResponse:
            return LLMGenerationResponse(
                content=_proposal().model_dump_json(),
                model="frozen-fixture",
                usage={
                    "prompt_tokens": 120,
                    "cached_tokens": 80,
                    "completion_tokens": 240,
                },
            )

    results = await benchmark_planner_profiles(
        FrozenProvider(),
        _packet(),
        profiles=(PlannerBenchmarkProfile("fixture-16k", 16384, 768),),
        samples=2,
    )
    assert results[0]["pass_rate"] == 1.0
    assert results[0]["prompt_tokens"] == 120
    assert results[0]["cached_tokens"] == 80
    assert results[0]["cache"]["hits"] == 1


def test_silent_prompt_uses_compact_silent_projection() -> None:
    packet = _packet()
    spec = compile_llm_proposal(_proposal(), packet).model_copy(
        update={"dialogue_turns": (), "intentional_vocal_events": (), "audio": "harbor ambience"}
    )
    prompt = PromptMaster().format(spec, workflow_role="START", picture_authority_required=False)
    assert "SILENT BRIDGE — no active speaker" in prompt
    assert "At every change of speaker" not in prompt
    assert "<d>[" not in prompt
    assert "BEGIN FROM THE EXACT APPROVED ENDING STATE" not in prompt
