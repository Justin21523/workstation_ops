from __future__ import annotations

import json

import httpx
import pytest

from h3_studio.api.routes.notifications import NotificationActionRequest
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMMessage
from h3_studio.notification_bots import _is_structured_reject_component, _reject_select_menu
from h3_studio.planning.schemas import ClipSpec, PlannedEndingState, StoryPacket
from h3_studio.production.ending_consistency import validate_ending_state_consistency
from h3_studio.production.ending_state import (
    EndingStateProvenance,
    build_segment_expected_ending_state,
    resolve_continuation_ending_projection,
)
from h3_studio.production.speaker_binding import SpeakerBinding
from h3_studio.production.speech_contract import (
    SpeechContract,
    validate_silent_text_audio,
)
from h3_studio.story.pacing_authority import (
    beat_completion_allowed,
    build_beat_execution_plan,
)
from h3_studio.story.packet import build_planner_input_payload, stable_planner_json


def _silent_spec(audio: str = "harbor water and stone footsteps") -> ClipSpec:
    return ClipSpec(
        purpose="Character A gathers courage before entering town",
        story_intent="A private decision becomes visible through movement.",
        style="stylized 3D, late golden-hour afternoon",
        continuity="one continuous moment at the harbor",
        camera="stable medium shot",
        actions="Character A grips the satchel and takes one measured step",
        audio=audio,
        ending_state="Character A is moving toward town",
        planned_ending_state=PlannedEndingState(
            description="Character A is moving toward town",
            character_states={"S-A": {"motion_state": "walking", "mouth_state": "closed"}},
            environment_state={
                "location": "harbor",
                "time_of_day": "late golden hour",
                "lighting_phase": "golden hour",
            },
            camera_state={"framing": "medium"},
            story_state={"confirmed_events": ["takes a step"]},
            speaker_boundary={
                "last_speaker": None,
                "active_speaker_at_boundary": None,
                "all_mouths_closed_at_boundary": True,
                "silent_tail_seconds": 0,
            },
        ),
        bindings=(
            {
                "speaker_key": "S-A",
                "subject_index": 1,
                "character_label": "Character A",
                "picture_slot_indexes": (1,),
                "audio_slot_index": 1,
            },
        ),
    )


def _packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Episode A",
        episode={"target_runtime_sec": 120, "visual_style": "golden afternoon, later night"},
        current_act={"id": "act-a", "title": "Act A"},
        current_scene={"id": "scene-a", "title": "Scene A"},
        current_beat={
            "id": "beat-a",
            "title": "Arrival",
            "required_events": ["takes a step", "enters town"],
            "exit_condition": "Character enters town",
        },
        act_title="Act A",
        scene_title="Scene A",
        beat_title="Arrival",
        goal="Arrive",
        conflict="Hesitation",
        required_change="Start moving",
        current_temporal_authority={
            "time_of_day": "late golden hour",
            "lighting_phase": "golden hour",
        },
        future_lighting_arc={
            "text": "sunset, twilight, night",
            "status": "ADVISORY_NOT_CURRENT",
        },
        beat_execution_plan={
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
            "accepted_clip_count": 1,
            "allowed_events_this_clip": ["takes a step"],
            "reserved_events_for_future_clips": ["enters town"],
            "required_events_remaining": ["takes a step", "enters town"],
            "exit_eligible": False,
        },
        clip_planning_envelope={
            "temporal_transition_authorized": False,
            "current_temporal_state": {"time_of_day": "late golden hour"},
        },
        beat_progress={"accepted_clip_count": 1},
    )


def test_silent_contract_rejects_hidden_vocal_instruction() -> None:
    spec = _silent_spec("harbor water and Luca's soft exhale")
    assert validate_silent_text_audio(spec)
    assert SpeechContract.from_clip_spec(spec).mode == "SILENT"


def test_silent_contract_allows_ambient_hum_and_murmur() -> None:
    """LF2-R4T-F12 live-run finding: "gentle village hum" and a "distant
    murmur of the harbor" are legitimate ambient soundscape descriptions,
    not a hidden character vocalization -- blocking on the bare word
    produced a false positive on a real live Clip 4 planning attempt."""
    spec = _silent_spec("gentle village hum and a distant murmur of the harbor")
    assert not validate_silent_text_audio(spec)
    assert SpeechContract.from_clip_spec(spec).mode == "SILENT"


def test_silent_contract_keeps_audio_projection_environmental() -> None:
    contract = SpeechContract.from_clip_spec(_silent_spec())
    assert contract.mode == "SILENT"
    assert contract.active_speakers == ()
    assert contract.intentional_vocal_events == ()


def test_ending_state_rejects_speaker_and_mouth_contradiction() -> None:
    errors = validate_ending_state_consistency(
        speech_mode="DIALOGUE",
        dialogue_turns=[{"speaker_key": "S-B"}],
        ending_state={
            "speaker_boundary": {
                "last_speaker": "S-B",
                "active_speaker_at_boundary": "S-A",
                "silent_tail_seconds": 0,
            },
            "character_states": {
                "S-A": {"mouth_state": "closed", "speech_state": "speaking"}
            },
        },
    )
    assert any("SPEAKER_CONTRADICTION" in error for error in errors)
    assert any("MOUTH_CONTRADICTION" in error for error in errors)


def test_ending_state_resolves_speaker_key_to_canonical_character_identity() -> None:
    """LF2-R4T-F15-G: ``character_states`` is canonically keyed by
    ``canonical_character_identity`` (Entity/Character identity), not by
    ``speaker_key`` -- a different namespace. Passing ``bindings`` must
    resolve ``speaker_boundary``'s speaker keys through that mapping so a
    genuine mouth/speech contradiction for the correctly-identified
    character is still detected, matching the real persisted shape produced
    by ``production/ending_state.py::build_planned_ending_state``."""
    bindings = (
        SpeakerBinding(
            speaker_key="s1",
            subject_index=1,
            character_label="Luca",
            entity_key="luca",
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="s2",
            subject_index=2,
            character_label="Alberto",
            entity_key="alberto",
            audio_slot_index=2,
        ),
    )
    errors = validate_ending_state_consistency(
        speech_mode="DIALOGUE",
        dialogue_turns=[{"speaker_key": "s1"}],
        ending_state={
            "speaker_boundary": {
                "last_speaker": "s1",
                "active_speaker_at_boundary": "s1",
                "silent_tail_seconds": 0,
            },
            "character_states": {
                # Keyed by canonical identity (entity_key), the real shape --
                # not by "s1"/"s2".
                "luca": {"mouth_state": "closed", "speech_state": "silent"},
                "alberto": {"mouth_state": "closed", "speech_state": "silent"},
            },
        },
        bindings=bindings,
    )
    assert any("MOUTH_CONTRADICTION" in error for error in errors)


def test_ending_state_no_false_positive_when_active_character_state_is_consistent() -> None:
    """Companion to the contradiction test above: a correctly-resolved,
    non-contradictory ending must not be flagged."""
    bindings = (
        SpeakerBinding(
            speaker_key="s1",
            subject_index=1,
            character_label="Luca",
            entity_key="luca",
            audio_slot_index=1,
        ),
    )
    errors = validate_ending_state_consistency(
        speech_mode="DIALOGUE",
        dialogue_turns=[{"speaker_key": "s1"}],
        ending_state={
            "speaker_boundary": {
                "last_speaker": "s1",
                "active_speaker_at_boundary": "s1",
                "silent_tail_seconds": 0,
            },
            "character_states": {
                "luca": {"mouth_state": "open/articulating", "speech_state": "speaking"},
            },
        },
        bindings=bindings,
    )
    assert not any("MOUTH_CONTRADICTION" in error for error in errors)


def test_contradictory_ending_projection_omits_disputed_facts_not_a_side() -> None:
    """LF2-R4T-F15-G: reproduces the shape of Clip 12's real stored
    contradiction -- description says "both mouths are closed" while the
    active speaker's character state says speaking/mouth open. The
    normalized runtime projection must mark the disputed speaker/mouth
    authority UNKNOWN, never silently resolve it to "mouth closed" (or any
    other side) merely because that sounds safer."""
    bindings = (
        SpeakerBinding(
            speaker_key="s1",
            subject_index=1,
            character_label="Luca",
            entity_key="luca",
            audio_slot_index=1,
        ),
    )
    raw = {
        "description": "Both mouths are closed at the final frame.",
        "character_states": {
            # Structurally contradictory: this character is the active
            # speaker at the boundary (below) with no silent tail, but its
            # own mouth_state says closed -- the actual detectable shape of
            # the Clip 12 defect (prose "both mouths closed" alongside a
            # structurally active, non-silent speaker).
            "luca": {"mouth_state": "closed", "speech_state": "speaking"},
        },
        "environment_state": {"time_of_day": "late golden hour"},
        "speaker_boundary": {
            "first_speaker": "s1",
            "last_speaker": "s1",
            "active_speaker_at_boundary": "s1",
            "silent_tail_seconds": 0.0,
            "all_mouths_closed_at_boundary": False,
        },
    }
    projected, provenance = resolve_continuation_ending_projection(
        raw,
        dialogue_turns=[{"speaker_key": "s1"}],
        speech_mode="DIALOGUE",
        bindings=bindings,
        source_provenance=EndingStateProvenance.HUMAN_CONFIRMED,
    )
    assert provenance == EndingStateProvenance.LEGACY_UNRESOLVED
    boundary = projected["speaker_boundary"]
    assert boundary["active_speaker_at_boundary"] is None
    assert boundary["all_mouths_closed_at_boundary"] is None
    assert boundary["resolution"] == "UNKNOWN_CONTRADICTORY_HISTORICAL_STATE"
    assert "mouth_state" not in projected["character_states"]["luca"]
    assert "speech_state" not in projected["character_states"]["luca"]
    # Non-disputed facts survive untouched.
    assert projected["environment_state"] == {"time_of_day": "late golden hour"}
    assert projected["description"] == raw["description"]


def test_clean_ending_projection_keeps_source_provenance_unchanged() -> None:
    bindings = (
        SpeakerBinding(
            speaker_key="s1",
            subject_index=1,
            character_label="Luca",
            entity_key="luca",
            audio_slot_index=1,
        ),
    )
    raw = {
        "character_states": {"luca": {"mouth_state": "closed", "speech_state": "silent"}},
        "speaker_boundary": {
            "last_speaker": "s1",
            "active_speaker_at_boundary": None,
            "silent_tail_seconds": 1.0,
        },
    }
    projected, provenance = resolve_continuation_ending_projection(
        raw,
        dialogue_turns=[{"speaker_key": "s1"}],
        speech_mode="DIALOGUE",
        bindings=bindings,
        source_provenance=EndingStateProvenance.PLANNED,
    )
    assert provenance == EndingStateProvenance.PLANNED
    assert projected == raw


def test_segment_expected_ending_derives_fresh_speaker_boundary_not_prior_clip() -> None:
    """LF2-R4T-F15-G: materialize_next_continuation_clip previously copied
    the PREVIOUS Clip's expected_ending_state_json verbatim onto every
    downstream continuation Clip. This proves the replacement builder
    derives first/last speaker and mouth closure from THIS segment's own
    turns, using a second segment whose speakers/content differ entirely
    from a stale prior-Clip ending it must not resemble."""
    stale_prior_clip_ending = {
        "speaker_boundary": {
            "first_speaker": "s2",
            "last_speaker": "s2",
            "active_speaker_at_boundary": "s2",
            "silent_tail_seconds": 0.0,
            "all_mouths_closed_at_boundary": False,
        },
        "character_states": {"alberto": {"mouth_state": "open/articulating"}},
    }
    segment_2_turns = (
        {"speaker_key": "s1", "text": "One more thing before we go inside."},
    )
    derived = build_segment_expected_ending_state(segment_2_turns, is_final_segment=True)
    boundary = derived["speaker_boundary"]
    assert boundary["first_speaker"] == "s1"
    assert boundary["last_speaker"] == "s1"
    assert boundary["active_speaker_at_boundary"] == "s1"
    assert derived != stale_prior_clip_ending


def test_segment_expected_ending_non_final_segment_hands_off_cleanly() -> None:
    """A non-final segment must never claim an active mid-utterance speaker
    at its boundary -- the next segment picks the line back up cleanly."""
    turns = ({"speaker_key": "s1", "text": "Part one of a long line"},)
    derived = build_segment_expected_ending_state(turns, is_final_segment=False)
    boundary = derived["speaker_boundary"]
    assert boundary["active_speaker_at_boundary"] is None
    assert boundary["all_mouths_closed_at_boundary"] is True


def test_planner_payload_is_bounded_and_future_arc_is_advisory() -> None:
    packet = _packet()
    payload = build_planner_input_payload(packet)
    encoded_a = stable_planner_json(payload)
    encoded_b = stable_planner_json(build_planner_input_payload(packet))
    assert encoded_a == encoded_b
    assert payload["environment"]["future_arc_is_advisory_only"] is True
    assert payload["beat_execution"]["reserved_events_for_future_clips"] == ["enters town"]
    assert "canonical_history" not in encoded_a


def test_beat_cannot_finish_before_hard_minimum_even_with_actual_evidence() -> None:
    beat = type(
        "BeatFixture",
        (),
        {
            "id": "beat-a",
            "min_clip_budget": 3,
            "target_clip_budget": 4,
            "max_clip_budget": 5,
            "required_events_json": ["one", "two"],
        },
    )()
    plan = build_beat_execution_plan(
        beat,
        accepted_clip_count=1,
        actual_events=["one", "two"],
        actual_exit_condition_met=False,
    )
    assert plan.status == "UNDER_MIN"
    assert not beat_completion_allowed(plan)


@pytest.mark.asyncio
async def test_planner_uses_request_generation_override_without_changing_provider_profile() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    provider = LlamaCppProvider(
        "http://test/v1",
        "qwen",
        generation_defaults={"temperature": 0.7, "top_p": 0.8},
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://test/v1"
        ),
    )
    await provider.generate(
        LLMGenerationRequest(
            messages=(LLMMessage(role="user", content="plan"),),
            temperature=0.25,
            top_p=0.9,
            use_request_generation_params=True,
        )
    )
    await provider.close()
    assert seen[0]["temperature"] == 0.25
    assert seen[0]["top_p"] == 0.9


def test_discord_rejection_reason_selector_reaches_review_path() -> None:
    assert _is_structured_reject_component(3, "h3:select_reject:signed-token")
    assert not _is_structured_reject_component(3, "h3:reject:signed-token")
    assert not _is_structured_reject_component(2, "h3:select_reject:signed-token")

    menu = _reject_select_menu("signed-token")
    select = menu["components"][0]
    assert select["min_values"] == 1
    assert select["max_values"] >= select["min_values"]
    assert {option["value"] for option in select["options"]} >= {
        "VISUAL_GLITCH",
        "WRONG_SPEAKER",
    }

    payload = NotificationActionRequest(
        action="reject",
        source="DISCORD",
        reasons=("VISUAL_GLITCH", "WRONG_SPEAKER"),
    )
    assert payload.reasons == ("VISUAL_GLITCH", "WRONG_SPEAKER")
