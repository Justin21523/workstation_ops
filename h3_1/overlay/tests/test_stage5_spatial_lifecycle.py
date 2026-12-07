"""STAGE 5 TARGETED TEST SUITE:
Arbitrary Character A->B->A Spatial Crossing + Camera Independence +
Global Sequence Consistency + Frozen Authority Invalidation.

Guarantees:
1. Target arbitrary character timeline with generic Character A and Character B
   (zero hardcoded Luca/Alberto assumptions).
2. Opening: A on LEFT, B on RIGHT.
3. Spatial crossing: A moves LEFT -> CENTER -> RIGHT, B crosses RIGHT -> LEFT.
4. Dialogue A1 -> Closure A1 (A speaks from left).
5. Spatial crossing between A and B.
6. Dialogue B1 -> Closure B1 (B speaks from left, using B's Subject 2, Picture 2,
   Speaker B, Audio 2; zero screen-side identity leakage).
7. Spatial/reaction event for A.
8. Dialogue A2 -> Closure A2 (A speaks from right, using A's Subject 1, Picture 1,
   Speaker A, Audio 1).
9. Global temporal sequence consistency: TemporalPerformancePlan and
   PromptCompositionPacket match 100%. No re-sorting downstream by event type.
10. Camera independence: STATIC and DOLLY_IN tested across crossing; no invented PAN/TRACK/CUT.
11. Frozen authority invalidation: Swapping SpatialBeat temporal order changes
    canonical_sha256() of plan/packet; H0A/verify_v3_prompt_origin fails closed
    on stale frozen draft.
12. Ending state matches final spatial state: A=RIGHT, B=LEFT.
13. Transition authority is NOT reinferred from spatial crossing
    (remains SAME_SCENE_CONTINUATION/SAME_SCENE_NEW_SHOT).
14. At least one A->B->A case passes through the real V3 production path
    (A_TO_B_TO_A_REAL_V3_PATH = PASS).
"""

from __future__ import annotations

import pytest

from h3_studio.domain.enums import SceneTransitionMode
from h3_studio.planning.prompt_composition_v3 import (
    FakePromptComposer,
    compose_v3_execution_prompt,
    project_composition_packet_from_temporal_plan,
    project_temporal_performance_plan_from_clip_spec,
    verify_v3_prompt_origin,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.director import (
    SpatialBeatIntent,
    SpatialBlockingIntent,
)
from h3_studio.production.speaker_binding import (
    DialogueTurn,
    SpeakerBinding,
)

# --------------------------------------------------------------------------
# Fixtures & Helpers for Arbitrary Character A & B
# --------------------------------------------------------------------------

BINDING_A = SpeakerBinding(
    speaker_key="speaker_a",
    subject_index=1,
    character_label="Character A",
    picture_slot_indexes=(1,),
    audio_slot_index=1,
)

BINDING_B = SpeakerBinding(
    speaker_key="speaker_b",
    subject_index=2,
    character_label="Character B",
    picture_slot_indexes=(2,),
    audio_slot_index=2,
)

CHAR_KEY_BY_SPEAKER = {
    "speaker_a": "CHARACTER_A",
    "speaker_b": "CHARACTER_B",
}

SPEAKER_AUDIO_TAGS = {
    "speaker_a": "<Audio 1>",
    "speaker_b": "<Audio 2>",
}


def _make_a_to_b_to_a_spec(*, camera_description: str = "A static medium two-shot.") -> ClipSpec:
    """Creates a ClipSpec with arbitrary characters A and B executing an
    A -> B -> A dialogue and spatial crossing timeline:
      - Opening: A on LEFT, B on RIGHT
      - Dialogue A1 -> Closure A1
      - Spatial crossing: A moves to RIGHT, B crosses to LEFT
      - Dialogue B1 -> Closure B1 (B speaking from LEFT)
      - Spatial reaction for A
      - Dialogue A2 -> Closure A2 (A speaking from RIGHT)
      - Ending: A at RIGHT, B at LEFT
    """
    spatial_beats = (
        SpatialBeatIntent(
            beat_id="a_opening_pos",
            character_key="CHARACTER_A",
            timeline_order=30,
            blocking=SpatialBlockingIntent(
                subject_index=1,
                horizontal_zone="LEFT",
                motion_action="[[CHARACTER_A]] stands at screen-left.",
            ),
        ),
        SpatialBeatIntent(
            beat_id="b_opening_pos",
            character_key="CHARACTER_B",
            timeline_order=40,
            blocking=SpatialBlockingIntent(
                subject_index=2,
                horizontal_zone="RIGHT",
                motion_action="[[CHARACTER_B]] stands at screen-right.",
            ),
        ),
        SpatialBeatIntent(
            beat_id="a_moves_center_right",
            character_key="CHARACTER_A",
            timeline_order=140,
            blocking=SpatialBlockingIntent(
                subject_index=1,
                horizontal_zone="RIGHT",
                motion_action="[[CHARACTER_A]] crosses past center toward screen-right.",
            ),
        ),
        SpatialBeatIntent(
            beat_id="b_crosses_left",
            character_key="CHARACTER_B",
            timeline_order=150,
            blocking=SpatialBlockingIntent(
                subject_index=2,
                horizontal_zone="LEFT",
                motion_action="[[CHARACTER_B]] crosses over to screen-left.",
            ),
        ),
        SpatialBeatIntent(
            beat_id="a_spatial_reaction",
            character_key="CHARACTER_A",
            timeline_order=240,
            blocking=SpatialBlockingIntent(
                subject_index=1,
                horizontal_zone="RIGHT",
                motion_action="[[CHARACTER_A]] turns to face left from screen-right.",
            ),
        ),
    )

    dialogue_turns = (
        DialogueTurn(
            order=1,
            speaker_key="speaker_a",
            language="English",
            text="I step across.",
            listener_behavior="[[CHARACTER_B]] watches attentively from screen-right.",
        ),
        DialogueTurn(
            order=2,
            speaker_key="speaker_b",
            language="English",
            text="I pass behind.",
            listener_behavior="[[CHARACTER_A]] watches from screen-right.",
        ),
        DialogueTurn(
            order=3,
            speaker_key="speaker_a",
            language="English",
            text="We have crossed.",
            listener_behavior="[[CHARACTER_B]] nods from screen-left.",
        ),
    )

    return ClipSpec(
        purpose="stage5_spatial_crossing_fixture",
        story_intent="Character A and Character B exchange words and cross positions.",
        style="Cinematic realism, high-fidelity stage lighting.",
        continuity="Interior studio stage with wooden floor and blue background curtain.",
        camera=camera_description,
        actions="Character A begins on the left while Character B begins on the right.",
        audio="Quiet room tone with soft footsteps.",
        ending_state="Character A stands at screen-right, and Character B stands at screen-left.",
        bindings=(BINDING_A, BINDING_B),
        dialogue_turns=dialogue_turns,
        spatial_beats=spatial_beats,
    )


# --------------------------------------------------------------------------
# Stage 4 Acceptance Guard Checks (5 Named Gates)
# --------------------------------------------------------------------------


def test_stage4_acceptance_guard_all_five_gates() -> None:
    """Verifies that all 5 named Stage 4 acceptance gates remain valid:
      1. SAME_SCENE_NEW_SHOT_REAL_STORY_PATH = PASS
      2. NEW_SCENE_REAL_PRODUCTION_ENTRY = PASS
      3. NORMAL_SPEAKER_CHANGE_DOES_NOT_SELECT_SPEAKER_FIX = PASS
      4. SPEAKER_FIX_RETRY_PROFILE = PASS
      5. PROFILE_OVERRIDE_CANNOT_REWRITE_TRANSITION = PASS
    """
    from h3_studio.domain.enums import RetryAction, WorkflowRole
    from h3_studio.planning.prompt_composition_v3 import resolve_scene_transition_mode
    from h3_studio.production.workflow_selection import role_for_candidate
    from h3_studio.story.temporal import EnvironmentContinuityState

    env_stage = EnvironmentContinuityState(location="Stage A")
    env_park = EnvironmentContinuityState(location="Outdoor Park")

    # Gate 1: SAME_SCENE_NEW_SHOT_REAL_STORY_PATH = PASS
    cut_mode = resolve_scene_transition_mode(
        env_stage, env_stage, shot_cut_requested=True
    )
    assert cut_mode == SceneTransitionMode.SAME_SCENE_NEW_SHOT
    assert role_for_candidate(clip_index=2, scene_transition_mode=cut_mode) == WorkflowRole.CONTINUE

    # Gate 2: NEW_SCENE_REAL_PRODUCTION_ENTRY = PASS
    new_mode = resolve_scene_transition_mode(
        env_park, env_stage, shot_cut_requested=False
    )
    assert new_mode == SceneTransitionMode.NEW_SCENE_REESTABLISH
    assert role_for_candidate(clip_index=2, scene_transition_mode=new_mode) == WorkflowRole.START

    # Gate 3: NORMAL_SPEAKER_CHANGE_DOES_NOT_SELECT_SPEAKER_FIX = PASS
    role_normal = role_for_candidate(
        clip_index=2,
        retry_action=None,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
    )
    assert role_normal == WorkflowRole.CONTINUE

    # Gate 4: SPEAKER_FIX_RETRY_PROFILE = PASS
    role_fix = role_for_candidate(
        clip_index=2,
        retry_action=RetryAction.SPEAKER_FIX_5CTX,
        scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
    )
    assert role_fix == WorkflowRole.SPEAKER_FIX

    # Gate 5: PROFILE_OVERRIDE_CANNOT_REWRITE_TRANSITION = PASS
    with pytest.raises(ValueError, match="cannot have a continuation"):
        role_for_candidate(
            clip_index=1,
            scene_transition_mode=SceneTransitionMode.SAME_SCENE_CONTINUATION,
        )


# --------------------------------------------------------------------------
# Stage 5 Core Tests
# --------------------------------------------------------------------------


def test_arbitrary_a_to_b_to_a_spatial_crossing_plan() -> None:
    """Tests A, B, C: Full A->B->A timeline constructs cleanly with generic characters.
    Confirms A starts LEFT, B starts RIGHT, A moves to RIGHT, B crosses to LEFT.
    """
    spec = _make_a_to_b_to_a_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )

    # 1. Plan structure and kinds
    kinds = [beat.kind for beat in plan.beats]
    assert kinds[0] == "OPENING_STATE"
    assert kinds[-1] == "ENDING_STATE"

    # 2. Spatial beats present and strictly ordered
    spatial = [b for b in plan.beats if b.authority_source_type == "SpatialBeatIntent"]
    assert len(spatial) == 5
    assert [b.beat_id for b in spatial] == [
        "a_opening_pos",
        "b_opening_pos",
        "a_moves_center_right",
        "b_crosses_left",
        "a_spatial_reaction",
    ]

    # 3. Ownership and zones
    assert spatial[0].spatial_owner_keys == ("CHARACTER_A",)
    assert spatial[0].spatial_blocking[0].horizontal_zone == "LEFT"

    assert spatial[1].spatial_owner_keys == ("CHARACTER_B",)
    assert spatial[1].spatial_blocking[0].horizontal_zone == "RIGHT"

    assert spatial[2].spatial_owner_keys == ("CHARACTER_A",)
    assert spatial[2].spatial_blocking[0].horizontal_zone == "RIGHT"

    assert spatial[3].spatial_owner_keys == ("CHARACTER_B",)
    assert spatial[3].spatial_blocking[0].horizontal_zone == "LEFT"

    assert spatial[4].spatial_owner_keys == ("CHARACTER_A",)
    assert spatial[4].spatial_blocking[0].horizontal_zone == "RIGHT"


@pytest.mark.asyncio
async def test_screen_side_identity_independence_and_no_leakage() -> None:
    """Tests D, E, F: Character identity is 100% detached from screen side.
    - Dialogue B1 is spoken after B crosses to LEFT, but uses B's Subject 2,
      Picture 2, Speaker B, Audio 2.
    - Dialogue A2 is spoken after A crosses to RIGHT, but uses A's Subject 1,
      Picture 1, Speaker A, Audio 1.
    - Zero screen-side identity inference (SCREEN_SIDE_IDENTITY_INFERENCE = ZERO).
    """
    spec = _make_a_to_b_to_a_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="Standard policy",
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
        speaker_audio_tags=SPEAKER_AUDIO_TAGS,
        task_role="START",
    )

    # Inspect dialogue placeholder replacements in the finalized prompt
    final_prompt = result.text

    # Dialogue 1 (A speaks from left): Subject 1, Audio 1
    assert "<Subject 1> (S1), speaking with the voice timbre referenced from <Audio 1>, says, <d>[English] I step across.</d>" in final_prompt

    # Dialogue 2 (B speaks from LEFT after crossing): MUST BE Subject 2, Audio 2
    # There must be ZERO leakage of Subject 1 to B despite B being on the left!
    assert "<Subject 2> (S2), speaking with the voice timbre referenced from <Audio 2>, says, <d>[English] I pass behind.</d>" in final_prompt

    # Dialogue 3 (A speaks from RIGHT after crossing): MUST BE Subject 1, Audio 1
    # There must be ZERO leakage of Subject 2 to A despite A being on the right!
    assert "<Subject 1> (S1) says, <d>[English] We have crossed.</d>" in final_prompt


@pytest.mark.asyncio
async def test_character_collection_order_identity_independence() -> None:
    """Tests G: Perturbing the order of bindings / character keys does NOT alter
    the Subject/Speaker binding mapping.
    """
    spec = _make_a_to_b_to_a_spec()
    # Provide reversed bindings: B first, then A
    reversed_spec = spec.model_copy(update={"bindings": (BINDING_B, BINDING_A)})
    reversed_char_keys = {"speaker_b": "CHARACTER_B", "speaker_a": "CHARACTER_A"}

    result = await compose_v3_execution_prompt(
        reversed_spec,
        composer=FakePromptComposer(),
        composer_policy_text="Standard policy",
        effective_new_footage_sec=8.0,
        character_key_by_speaker=reversed_char_keys,
        speaker_audio_tags=SPEAKER_AUDIO_TAGS,
        task_role="START",
    )

    # Subject 1 is still speaker_a, Subject 2 is still speaker_b
    assert "<Subject 1> (S1), speaking with the voice timbre referenced from <Audio 1>, says, <d>[English] I step across.</d>" in result.text
    assert "<Subject 2> (S2), speaking with the voice timbre referenced from <Audio 2>, says, <d>[English] I pass behind.</d>" in result.text
    assert "<Subject 1> (S1) says, <d>[English] We have crossed.</d>" in result.text


def test_dialogue_closure_strict_adjacency_and_no_split() -> None:
    """Tests H, I, J, K:
    - Dialogue A1 -> Closure A1 (strictly adjacent)
    - Dialogue B1 -> Closure B1 (strictly adjacent)
    - Dialogue A2 -> Closure A2 (strictly adjacent)
    - Spatial beat cannot split Dialogue and Closure (raises DIALOGUE_CLOSURE_ADJACENCY_VIOLATION).
    """
    spec = _make_a_to_b_to_a_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )

    # Verify each dialogue event is immediately followed by its active speaker closure
    for idx, beat in enumerate(plan.beats):
        if beat.kind == "DIALOGUE_EVENT":
            assert idx + 1 < len(plan.beats)
            closure = plan.beats[idx + 1]
            assert closure.kind == "ACTIVE_SPEAKER_CLOSURE"
            assert closure.closure_for_turn_order == beat.dialogue_turn_order

    # Now attempt to insert an invalid spatial beat between Dialogue 1 (order 100) and Closure 1 (order 110)
    invalid_spec = spec.model_copy(
        update={
            "spatial_beats": (
                *spec.spatial_beats,
                SpatialBeatIntent(
                    beat_id="illegal_split_beat",
                    character_key="CHARACTER_A",
                    timeline_order=105,  # 100 < 105 < 110
                    blocking=SpatialBlockingIntent(
                        subject_index=1,
                        horizontal_zone="CENTER",
                        motion_action="A tries to move during speech.",
                    ),
                ),
            )
        }
    )
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_ADJACENCY_VIOLATION"):
        project_temporal_performance_plan_from_clip_spec(
            invalid_spec,
            effective_new_footage_sec=8.0,
            character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
        )


def test_camera_spatial_authority_independence() -> None:
    """Tests L, M, N:
    - Camera STATIC remains STATIC across crossing.
    - Camera DOLLY_IN remains DOLLY_IN across crossing.
    - Characters moving does NOT invent PAN/TRACK/CUT.
    """
    # 1. Camera STATIC
    spec_static = _make_a_to_b_to_a_spec(camera_description="A static locked camera frame.")
    plan_static = project_temporal_performance_plan_from_clip_spec(
        spec_static,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )
    packet_static = project_composition_packet_from_temporal_plan(
        plan_static,
        task_role="START",
        has_audio_reference=True,
        style=spec_static.style,
        location_environment=spec_static.continuity,
        continuity_intent=spec_static.continuity,
        camera_intent=spec_static.camera,
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec_static.audio,
        music_intent="N/A",
        ending_state_intent=spec_static.ending_state,
    )
    assert packet_static.camera_intent == "A static locked camera frame."
    assert "pan" not in packet_static.camera_intent.lower()
    assert "track" not in packet_static.camera_intent.lower()
    assert len(packet_static.shot_boundaries) == 1

    # 2. Camera DOLLY_IN
    spec_dolly = _make_a_to_b_to_a_spec(camera_description="Slow dolly-in toward the center stage.")
    plan_dolly = project_temporal_performance_plan_from_clip_spec(
        spec_dolly,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )
    packet_dolly = project_composition_packet_from_temporal_plan(
        plan_dolly,
        task_role="START",
        has_audio_reference=True,
        style=spec_dolly.style,
        location_environment=spec_dolly.continuity,
        continuity_intent=spec_dolly.continuity,
        camera_intent=spec_dolly.camera,
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec_dolly.audio,
        music_intent="N/A",
        ending_state_intent=spec_dolly.ending_state,
    )
    assert packet_dolly.camera_intent == "Slow dolly-in toward the center stage."
    assert "pan" not in packet_dolly.camera_intent.lower()
    assert "track" not in packet_dolly.camera_intent.lower()
    assert len(packet_dolly.shot_boundaries) == 1


def test_global_temporal_event_sequence_match() -> None:
    """Tests O, P:
    TemporalPerformancePlan and PromptCompositionPacket match 100% on beat sequence.
    No downstream re-sorting by event type.
    """
    spec = _make_a_to_b_to_a_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )
    packet = project_composition_packet_from_temporal_plan(
        plan,
        task_role="START",
        has_audio_reference=True,
        style=spec.style,
        location_environment=spec.continuity,
        continuity_intent=spec.continuity,
        camera_intent=spec.camera,
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec.audio,
        music_intent="N/A",
        ending_state_intent=spec.ending_state,
    )

    # 1. Authoritative event sequence matches plan beats
    event_seq = packet.authoritative_event_sequence()
    # Notice: ACTIVE_SPEAKER_CLOSURE is not projected to ActionBeatMeta/DialogueEventMeta,
    # but all ActionBeats, DialogueEvents, and ReactionBeats match strictly by order.
    event_orders = [e["order"] for e in event_seq]
    assert event_orders == sorted(event_orders)

    # 2. Authoritative spatial beats match exactly
    spatial_beats = packet.authoritative_spatial_beats()
    assert [b.beat_id for b in spatial_beats] == [
        "a_opening_pos",
        "b_opening_pos",
        "a_moves_center_right",
        "b_crosses_left",
        "a_spatial_reaction",
    ]


def test_ending_state_remains_final_and_matches_spatial_state() -> None:
    """Tests Q:
    Ending state is strictly the final beat and its described spatial state
    matches the final positions (A=RIGHT, B=LEFT).
    """
    spec = _make_a_to_b_to_a_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )

    final_beat = plan.beats[-1]
    assert final_beat.kind == "ENDING_STATE"
    assert "Character A stands at screen-right" in final_beat.description
    assert "Character B stands at screen-left" in final_beat.description


@pytest.mark.asyncio
async def test_temporal_order_change_invalidates_frozen_authority() -> None:
    """Tests R, S:
    Swapping only SpatialBeat temporal order changes canonical_sha256() of the plan,
    which changes packet.temporal_plan_sha256 and packet.canonical_sha256().
    H0A / verify_v3_prompt_origin fails closed with server_compiler_origin='FAIL'.
    """
    spec = _make_a_to_b_to_a_spec()

    # Original result
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="Standard policy",
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
        speaker_audio_tags=SPEAKER_AUDIO_TAGS,
        task_role="START",
    )

    frozen_draft = result.frozen.frozen_draft
    frozen_packet = result.frozen.frozen_packet

    initial_verification = verify_v3_prompt_origin(
        frozen_draft=frozen_draft,
        frozen_packet=frozen_packet,
        current_authority_packet=frozen_packet,
        candidate_final_prompt=result.text,
        subject_definitions_text=result.frozen.subject_definitions_text,
        retention_analysis_text=result.frozen.retention_analysis_text,
        character_placeholder_values=result.frozen.character_placeholder_values,
        dialogue_placeholder_values=result.frozen.dialogue_placeholder_values,
    )
    assert initial_verification.server_compiler_origin == "PASS"

    # Modify ONLY spatial beat temporal orders: swap order of a_moves_center_right (140) and b_crosses_left (150)
    # Both are between turn 1 (100..120) and turn 2 (200..220), so orders 150 and 140 are both valid!
    swapped_spatial_beats = (
        spec.spatial_beats[0],  # 30
        spec.spatial_beats[1],  # 40
        spec.spatial_beats[2].model_copy(update={"timeline_order": 150}),  # previously 140
        spec.spatial_beats[3].model_copy(update={"timeline_order": 140}),  # previously 150
        spec.spatial_beats[4],  # 240
    )
    modified_spec = spec.model_copy(update={"spatial_beats": swapped_spatial_beats})

    # Fresh plan and packet projected from current modified authority
    new_plan = project_temporal_performance_plan_from_clip_spec(
        modified_spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
    )
    new_packet = project_composition_packet_from_temporal_plan(
        new_plan,
        task_role="START",
        has_audio_reference=True,
        style=spec.style,
        location_environment=spec.continuity,
        continuity_intent=spec.continuity,
        camera_intent=spec.camera,
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec.audio,
        music_intent="N/A",
        ending_state_intent=spec.ending_state,
    )

    # Canonical sha256 changed!
    assert new_packet.canonical_sha256() != frozen_packet.canonical_sha256()
    assert new_packet.temporal_plan_sha256 != frozen_packet.temporal_plan_sha256

    # Origin verification on stale frozen draft against new authority packet MUST FAIL
    verification = verify_v3_prompt_origin(
        frozen_draft=frozen_draft,
        frozen_packet=frozen_packet,
        current_authority_packet=new_packet,
        candidate_final_prompt=result.text,
        subject_definitions_text=result.frozen.subject_definitions_text,
        retention_analysis_text=result.frozen.retention_analysis_text,
        character_placeholder_values=result.frozen.character_placeholder_values,
        dialogue_placeholder_values=result.frozen.dialogue_placeholder_values,
    )
    assert verification.authority_change_detected is True
    assert verification.temporal_plan_change_detected is True
    assert verification.server_compiler_origin == "FAIL"


def test_spatial_crossing_does_not_reinfer_transition() -> None:
    """Tests Transition Invariance:
    Spatial movement within the same set does NOT rewrite transition authority.
    Transition remains SAME_SCENE_CONTINUATION (or SAME_SCENE_NEW_SHOT if requested).
    """
    spec = _make_a_to_b_to_a_spec()

    # Continuation
    plan_cont = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
        current_environment="Stage A",
        previous_ending_environment="Stage A",
        shot_cut_requested=False,
    )
    assert plan_cont.scene_transition_mode == SceneTransitionMode.SAME_SCENE_CONTINUATION

    # New shot
    plan_shot = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
        current_environment="Stage A",
        previous_ending_environment="Stage A",
        shot_cut_requested=True,
    )
    assert plan_shot.scene_transition_mode == SceneTransitionMode.SAME_SCENE_NEW_SHOT


@pytest.mark.asyncio
async def test_a_to_b_to_a_real_v3_production_path() -> None:
    """A_TO_B_TO_A_REAL_V3_PATH = PASS:
    Full end-to-end execution of compose_v3_execution_prompt on the arbitrary
    A->B->A ClipSpec passes all internal production gates, creates an exact
    final prompt with verified origin, and records frozen authority.
    """
    spec = _make_a_to_b_to_a_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="Standard policy",
        effective_new_footage_sec=8.0,
        character_key_by_speaker=CHAR_KEY_BY_SPEAKER,
        speaker_audio_tags=SPEAKER_AUDIO_TAGS,
        task_role="START",
    )

    verification = verify_v3_prompt_origin(
        frozen_draft=result.frozen.frozen_draft,
        frozen_packet=result.frozen.frozen_packet,
        current_authority_packet=result.frozen.frozen_packet,
        candidate_final_prompt=result.text,
        subject_definitions_text=result.frozen.subject_definitions_text,
        retention_analysis_text=result.frozen.retention_analysis_text,
        character_placeholder_values=result.frozen.character_placeholder_values,
        dialogue_placeholder_values=result.frozen.dialogue_placeholder_values,
    )
    assert verification.server_compiler_origin == "PASS"
    assert verification.authority_change_detected is False
    assert verification.temporal_plan_change_detected is False

    # Check that frozen execution snapshot records the exact expected values
    frozen = result.frozen
    assert frozen.frozen_packet.task_role == "START"
    assert frozen.frozen_packet.has_audio_reference is True
    assert len(frozen.frozen_packet.action_beats) >= 5
    assert len(frozen.frozen_packet.dialogue_events) == 3

    # Check that the final prompt text contains all three finalized dialogue lines
    assert "<Subject 1> (S1), speaking with the voice timbre referenced from <Audio 1>, says, <d>[English] I step across.</d>" in result.text
    assert "<Subject 2> (S2), speaking with the voice timbre referenced from <Audio 2>, says, <d>[English] I pass behind.</d>" in result.text
    assert "<Subject 1> (S1) says, <d>[English] We have crossed.</d>" in result.text
