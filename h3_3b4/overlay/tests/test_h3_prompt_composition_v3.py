"""H3 HYBRID PROMPT COMPOSER V3 -- offline regression matrix (timeline-first).

Uses only FakePromptComposer / deterministic fixtures -- never requires a
live Qwen/llama-server. Covers: TemporalPerformancePlan canonicalization,
temporal event coverage (replan-required vs. sustained-state-covered),
beat-sequence draft validation, field-scoped placeholder authority,
single-owner dialogue-event finalization, bounded packet-locked repair,
T2-H0A split verification (including temporal-plan authority
invalidation), and NO_DIALOGUE / arbitrary-Character non-regression.
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest
from pydantic import ValidationError

from h3_studio.domain.enums import SceneTransitionMode, SpeechRate
from h3_studio.planning.h3_execution_prompt import H3ExecutionPromptResult
from h3_studio.planning.prompt_composition_v3 import (
    BeatSegment,
    FakePromptComposer,
    GlobalTemporalOrder,
    PromptCompositionPacket,
    PromptDraft,
    PromptFinalizationError,
    TemporalBeat,
    TemporalPerformancePlan,
    TemporalPerformanceReplanRequired,
    _resolve_visual_subject_by_character,
    adapt_v3_result_to_h3_execution_prompt_result,
    compose_prompt_draft,
    compose_v3_execution_prompt,
    default_fake_draft,
    evaluate_temporal_event_coverage,
    evaluate_v3_final_prompt_gates,
    finalize_prompt_draft,
    plan_dialogue_arc_v3_segments,
    plan_long_dialogue_v3_segments,
    project_composition_packet_from_temporal_plan,
    project_temporal_performance_plan_for_silent_clip_spec,
    project_temporal_performance_plan_from_clip_spec,
    validate_prompt_draft,
    validate_v3_dimension_coverage,
    validate_v3_production_temporal_plan,
    verify_v3_prompt_origin,
)
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.dialogue_arc import DialogueArcTurn, build_dialogue_arc_plan
from h3_studio.production.director import ShotIntent, SpatialBeatIntent, SpatialBlockingIntent
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

# --------------------------------------------------------------------------
# R1 Target 1's real typed authority (acceptance_runs/t2_r1_realistic_
# 20260909T164119Z/lab.db, Candidate ed81d22a...), reprojected as a
# TemporalPerformancePlan: opening gesture -> dialogue -> reaction ->
# ending. feasibility_window_sec values are the real backend timing
# authority (5.17s target, dialogue estimated 2.15s); the surrounding
# opening/reaction/ending beats are SUSTAINED/ENDING so no gap exists.
# --------------------------------------------------------------------------


def _r1_temporal_plan(**overrides: object) -> TemporalPerformancePlan:
    beats = overrides.pop("beats", None) or (
        TemporalBeat(
            beat_id="opening_gesture",
            order=1,
            kind="PHYSICAL_ACTION",
            duration_kind="SUSTAINED",
            authority_source_type="ActionBeat",
            authority_source_key="action_1",
            involved_character_keys=("CHARACTER_A",),
            feasibility_window_sec=(0.0, 0.7),
            description="Luca gestures toward the harbor.",
        ),
        TemporalBeat(
            beat_id="dialogue_1",
            order=2,
            kind="DIALOGUE_EVENT",
            duration_kind="INSTANT",
            authority_source_type="DialogueEvent",
            authority_source_key="turn_1",
            involved_character_keys=("CHARACTER_A",),
            active_speaker_key="CHARACTER_A",
            feasibility_window_sec=(0.7, 2.85),
            description="shares a personal memory",
        ),
        TemporalBeat(
            beat_id="listener_reaction",
            order=3,
            kind="LISTENER_REACTION",
            duration_kind="SUSTAINED",
            authority_source_type="ReactionBeat",
            authority_source_key="reaction_1",
            involved_character_keys=("CHARACTER_B",),
            active_speaker_key="CHARACTER_B",
            feasibility_window_sec=(2.85, 4.0),
            description="Alberto listens attentively.",
        ),
        TemporalBeat(
            beat_id="ending_state",
            order=4,
            kind="ENDING_STATE",
            duration_kind="ENDING",
            authority_source_type="EndingState",
            authority_source_key="ending_1",
            involved_character_keys=("CHARACTER_A", "CHARACTER_B"),
            feasibility_window_sec=(4.0, 5.17),
            description="Luca finishes and closes their mouth; Alberto remains silent.",
        ),
    )
    values: dict[str, object] = dict(target_duration_sec=5.17, beats=beats)
    values.update(overrides)
    return TemporalPerformancePlan.model_validate(values)


def _r1_target1_packet(
    *, plan: TemporalPerformancePlan | None = None, **overrides: object
) -> PromptCompositionPacket:
    resolved_plan = plan or _r1_temporal_plan()
    packet = project_composition_packet_from_temporal_plan(
        resolved_plan,
        task_role="START",
        has_audio_reference=True,
        style="Stylized 3D animation, late golden-hour harbor light, stable character identity.",
        location_environment="Portorosso harbor promenade, dusk.",
        continuity_intent="Remain in the same harbor geography with the same clothing, props, and environment.",
        camera_intent="Begin in a restrained medium two-shot holding both subjects readable. "
        "The camera holds a static shot, ending in the same composition.",
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent="Harbor water and light wind.",
        music_intent="N/A",
        ending_state_intent="Luca finishes and closes their mouth; Alberto remains silent.",
    )
    if overrides:
        packet = packet.model_copy(update=overrides)
    return packet


def _no_dialogue_plan() -> TemporalPerformancePlan:
    return TemporalPerformancePlan(
        target_duration_sec=4.0,
        beats=(
            TemporalBeat(
                beat_id="watch_water",
                order=1,
                kind="PHYSICAL_ACTION",
                duration_kind="SUSTAINED",
                authority_source_type="ActionBeat",
                authority_source_key="action_1",
                involved_character_keys=("CHARACTER_A",),
                feasibility_window_sec=(0.0, 4.0),
                description="Luca watches the water.",
            ),
        ),
    )


def _no_dialogue_packet(**overrides: object) -> PromptCompositionPacket:
    packet = project_composition_packet_from_temporal_plan(
        _no_dialogue_plan(),
        task_role="START",
        has_audio_reference=False,
        style="Quiet observational realism.",
        location_environment="Empty pier at dawn.",
        continuity_intent="Preserve the same pier geometry.",
        camera_intent="The camera holds a static shot.",
        character_keys=("CHARACTER_A",),
        soundscape_intent="Gentle waves and distant gulls.",
        music_intent="N/A",
        ending_state_intent="Luca remains still, watching the horizon.",
    )
    if overrides:
        packet = packet.model_copy(update=overrides)
    return packet


# --- TemporalPerformancePlan canonicalization / hashing -------------------


def test_temporal_plan_canonical_hash_is_deterministic_across_repeated_projection() -> None:
    plan_a = _r1_temporal_plan()
    plan_b = _r1_temporal_plan()
    assert plan_a.canonical_sha256() == plan_b.canonical_sha256()


def test_temporal_plan_canonical_hash_changes_when_beat_order_changes() -> None:
    baseline = _r1_temporal_plan()
    beats = list(baseline.beats)
    beats[0], beats[1] = (
        beats[1].model_copy(update={"order": 1}),
        beats[0].model_copy(update={"order": 2}),
    )
    reordered = _r1_temporal_plan(beats=tuple(sorted(beats, key=lambda b: b.order)))
    assert baseline.canonical_sha256() != reordered.canonical_sha256()


def test_temporal_plan_rejects_non_ascending_or_duplicate_order() -> None:
    with pytest.raises(ValidationError):
        _r1_temporal_plan(
            beats=(
                TemporalBeat(
                    beat_id="a",
                    order=1,
                    kind="PHYSICAL_ACTION",
                    authority_source_type="ActionBeat",
                    authority_source_key="a",
                    description="a",
                ),
                TemporalBeat(
                    beat_id="b",
                    order=1,
                    kind="PHYSICAL_ACTION",
                    authority_source_type="ActionBeat",
                    authority_source_key="b",
                    description="b",
                ),
            )
        )


# --- Temporal event coverage: the pre-composition replan gate -------------


def test_short_dialogue_with_rich_surrounding_coverage_passes() -> None:
    """The exact original DIALOGUE_EXTRA shape, made safe: short dialogue
    PLUS real authorized surrounding coverage (sustained opening, listener
    reaction, ending state) leaves no semantic vacuum."""
    plan = _r1_temporal_plan()
    result = evaluate_temporal_event_coverage(plan)
    assert result.covered is True
    assert result.reason == "TEMPORAL_EVENT_COVERAGE_OK"


def test_short_dialogue_with_no_post_dialogue_coverage_fails_and_requires_replan() -> None:
    """The exact original DIALOGUE_EXTRA shape, left unsafe: a short
    DialogueEvent with nothing authorized to occupy the remaining target
    duration -- this must be caught BEFORE the Composer is ever called,
    never patched by asking the Composer to invent filler."""
    plan = TemporalPerformancePlan(
        target_duration_sec=5.17,
        beats=(
            TemporalBeat(
                beat_id="dialogue_1",
                order=1,
                kind="DIALOGUE_EVENT",
                duration_kind="INSTANT",
                authority_source_type="DialogueEvent",
                authority_source_key="turn_1",
                active_speaker_key="CHARACTER_A",
                feasibility_window_sec=(0.0, 2.15),
                description="shares a personal memory",
            ),
        ),
    )
    result = evaluate_temporal_event_coverage(plan)
    assert result.covered is False
    assert result.reason == "INSUFFICIENT_TEMPORAL_EVENT_COVERAGE"
    assert result.uncovered_intervals  # the trailing 2.15s-5.17s gap
    with pytest.raises(TemporalPerformanceReplanRequired):
        if not result.covered:
            raise TemporalPerformanceReplanRequired(result)


def test_beats_without_known_window_do_not_silently_close_gaps() -> None:
    """An under-specified plan (a beat with no feasibility_window_sec at
    all) must fail closed, never be assumed to cover its interval."""
    plan = TemporalPerformancePlan(
        target_duration_sec=5.0,
        beats=(
            TemporalBeat(
                beat_id="vague",
                order=1,
                kind="CAMERA_PROGRESS",
                authority_source_type="CameraIntent",
                authority_source_key="cam_1",
                description="The camera moves.",
            ),
        ),
    )
    result = evaluate_temporal_event_coverage(plan)
    assert result.covered is False


# --- Beat-sequence draft validation (structural, not regex-guessed) -------


def test_clean_default_draft_passes_all_gates_for_r1() -> None:
    packet = _r1_target1_packet()
    draft = default_fake_draft(packet)
    assert validate_prompt_draft(draft, packet) == ()


def test_missing_beat_reference_detected() -> None:
    packet = _r1_target1_packet()
    seq = packet.authoritative_beat_id_sequence()
    draft = PromptDraft(
        summary_text="[reference generation + audio reference] test.",
        beat_segments=(
            BeatSegment(beat_ids=(seq[0],), text="Opening only."),
            BeatSegment(beat_ids=(seq[1],), text="[[DIALOGUE_EVENT_1]]"),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    errors = validate_prompt_draft(draft, packet)
    assert any(e.startswith("ALL_REQUIRED_TEMPORAL_BEATS_REFERENCED") for e in errors)


def test_reordered_beat_reference_detected() -> None:
    packet = _r1_target1_packet()
    seq = list(packet.authoritative_beat_id_sequence())
    swapped = [seq[1], seq[0], *seq[2:]]
    draft = PromptDraft(
        summary_text="[reference generation + audio reference] test.",
        beat_segments=tuple(
            BeatSegment(beat_ids=(bid,), text="[[DIALOGUE_EVENT_1]]" if bid == seq[1] else "text")
            for bid in swapped
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    errors = validate_prompt_draft(draft, packet)
    assert "TEMPORAL_BEAT_SEQUENCE_MATCH" in errors


def test_unauthorized_beat_id_rejected() -> None:
    packet = _r1_target1_packet()
    draft = default_fake_draft(packet)
    tampered = draft.model_copy(
        update={
            "beat_segments": (
                *draft.beat_segments,
                BeatSegment(beat_ids=("invented_beat",), text="extra"),
            )
        }
    )
    errors = validate_prompt_draft(tampered, packet)
    assert any(e.startswith("NO_UNAUTHORIZED_TEMPORAL_EVENT") for e in errors)


def test_adjacent_non_dialogue_beats_may_be_grouped_in_one_segment() -> None:
    """Directive Sec. 23: a Beat is not forced into one sentence -- two
    adjacent non-dialogue beats described together must still pass."""
    packet = _r1_target1_packet()
    seq = packet.authoritative_beat_id_sequence()
    draft = PromptDraft(
        summary_text="[reference generation + audio reference] test.",
        beat_segments=(
            BeatSegment(beat_ids=(seq[0],), text="Luca gestures toward the harbor."),
            BeatSegment(beat_ids=(seq[1],), text="[[DIALOGUE_EVENT_1]]"),
            # listener_reaction + ending_state grouped together:
            BeatSegment(
                beat_ids=(seq[2], seq[3]),
                text="Alberto listens, then both settle into the ending state.",
            ),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    assert validate_prompt_draft(draft, packet) == ()


# --- Field-scoped placeholder authority (unchanged from prior pass) -------


def test_dialogue_placeholder_forbidden_in_summary_field() -> None:
    packet = _r1_target1_packet()
    draft = PromptDraft(
        summary_text="Luca speaks [[DIALOGUE_EVENT_1]] to Alberto.",
        beat_segments=(
            BeatSegment(
                beat_ids=packet.authoritative_beat_id_sequence(), text="[[DIALOGUE_EVENT_1]]"
            ),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    errors = validate_prompt_draft(draft, packet)
    assert any(
        error.startswith("PLACEHOLDER_OUT_OF_SCOPE:summary_text:DIALOGUE_EVENT_1")
        for error in errors
    )


def test_reserved_h3_syntax_leak_is_a_hard_fail_in_any_field() -> None:
    packet = _r1_target1_packet()
    draft = PromptDraft(
        summary_text="[reference generation + audio reference] test.",
        beat_segments=(
            BeatSegment(
                beat_ids=packet.authoritative_beat_id_sequence(),
                text="<Subject 1> says <d>[English] hello</d> while [[CHARACTER_B]] listens.",
            ),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    errors = validate_prompt_draft(draft, packet)
    assert "RESERVED_H3_SYNTAX_LEAK:detailed_description_text" in errors


# --- Single-owner dialogue-event finalization ------------------------------


def test_finalizer_replaces_dialogue_placeholder_with_one_authoritative_sentence() -> None:
    packet = _r1_target1_packet()
    draft = default_fake_draft(packet)
    final_text = finalize_prompt_draft(
        draft,
        subject_definitions_text="<Subject 1> is Luca...",
        retention_analysis_text="<Subject 1>: fully_preserved...",
        character_placeholder_values={"CHARACTER_A": "Luca", "CHARACTER_B": "Alberto"},
        dialogue_placeholder_values={
            "DIALOGUE_EVENT_1": (
                "<Subject 1> (S1) <Audio 1> says: "
                "<d>[English] I kept the old compass beside me through storms.</d>"
            )
        },
    )
    assert (
        final_text.count("<d>[English] I kept the old compass beside me through storms.</d>") == 1
    )
    assert "[[DIALOGUE_EVENT_1]]" not in final_text
    assert final_text.count("says:") == 1


def test_finalizer_fails_on_unresolved_placeholder() -> None:
    packet = _r1_target1_packet()
    draft = default_fake_draft(packet)
    with pytest.raises(PromptFinalizationError):
        finalize_prompt_draft(
            draft,
            subject_definitions_text="x",
            retention_analysis_text="x",
            character_placeholder_values={"CHARACTER_A": "Luca"},
            dialogue_placeholder_values={"DIALOGUE_EVENT_1": "<d>[English] hi</d>"},
        )


# --- Bounded, packet-locked repair -----------------------------------------


@pytest.mark.asyncio
async def test_compose_prompt_draft_first_attempt_pass() -> None:
    packet = _r1_target1_packet()
    outcome = await compose_prompt_draft(packet, FakePromptComposer())
    assert outcome.first_composition_pass is True
    assert outcome.failed is False
    assert len(outcome.attempts) == 1


@pytest.mark.asyncio
async def test_compose_prompt_draft_bounded_repair_then_success() -> None:
    packet = _r1_target1_packet()
    calls = {"n": 0}

    def factory(pkt: PromptCompositionPacket, repair_errors: tuple[str, ...]) -> PromptDraft:
        calls["n"] += 1
        if calls["n"] == 1:
            return PromptDraft(
                summary_text="[reference generation + audio reference] test.",
                beat_segments=(
                    BeatSegment(
                        beat_ids=(pkt.authoritative_beat_id_sequence()[0],), text="incomplete"
                    ),
                ),
                soundscape_text=pkt.soundscape_intent,
                music_text=pkt.music_intent,
            )
        assert repair_errors
        return default_fake_draft(pkt)

    outcome = await compose_prompt_draft(packet, FakePromptComposer(draft_factory=factory))
    assert outcome.first_composition_pass is False
    assert outcome.failed is False
    assert len(outcome.attempts) == 2
    assert outcome.attempts[0].packet_sha256 == outcome.attempts[1].packet_sha256


@pytest.mark.asyncio
async def test_compose_prompt_draft_fails_after_bounded_repair_exhausted() -> None:
    packet = _r1_target1_packet()

    def always_broken(pkt: PromptCompositionPacket, repair_errors: tuple[str, ...]) -> PromptDraft:
        return PromptDraft(
            summary_text="[reference generation + audio reference] test.",
            beat_segments=(
                BeatSegment(beat_ids=("__intro__",), text="no beats referenced at all here."),
            ),
            soundscape_text=pkt.soundscape_intent,
            music_text=pkt.music_intent,
        )

    outcome = await compose_prompt_draft(packet, FakePromptComposer(draft_factory=always_broken))
    assert outcome.failed is True
    assert outcome.draft is None
    assert len(outcome.attempts) == 2


# --- NO_DIALOGUE non-regression --------------------------------------------


def test_no_dialogue_packet_has_zero_dialogue_events_and_valid_draft() -> None:
    packet = _no_dialogue_packet()
    assert packet.dialogue_events == ()
    draft = default_fake_draft(packet)
    assert validate_prompt_draft(draft, packet) == ()
    assert "DIALOGUE_EVENT" not in draft.detailed_description_text


def test_no_dialogue_coverage_passes_via_sustained_state() -> None:
    result = evaluate_temporal_event_coverage(_no_dialogue_plan())
    assert result.covered is True


# --- Arbitrary Character identities (no hardcoded Luca/Alberto) -----------


def test_composition_packet_supports_arbitrary_character_keys_and_count() -> None:
    plan = TemporalPerformancePlan(
        target_duration_sec=3.0,
        beats=(
            TemporalBeat(
                beat_id="dlg",
                order=1,
                kind="DIALOGUE_EVENT",
                authority_source_type="DialogueEvent",
                authority_source_key="t1",
                active_speaker_key="CHARACTER_Z",
                feasibility_window_sec=(0.0, 1.5),
                description="greets the group",
            ),
            TemporalBeat(
                beat_id="end",
                order=2,
                kind="ENDING_STATE",
                duration_kind="ENDING",
                authority_source_type="EndingState",
                authority_source_key="e1",
                feasibility_window_sec=(1.5, 3.0),
                description="the group settles.",
            ),
        ),
    )
    packet = project_composition_packet_from_temporal_plan(
        plan,
        task_role="START",
        has_audio_reference=True,
        style="s",
        location_environment="l",
        continuity_intent="c",
        camera_intent="cam",
        character_keys=("CHARACTER_X", "CHARACTER_Y", "CHARACTER_Z"),
        soundscape_intent="s",
        music_intent="N/A",
        ending_state_intent="e",
    )
    draft = default_fake_draft(packet)
    assert validate_prompt_draft(draft, packet) == ()


# --- Multi-turn ordering: A->B and A->B->A ---------------------------------


def _multi_turn_plan(*, speakers: tuple[str, ...]) -> TemporalPerformancePlan:
    beats: list[TemporalBeat] = []
    t = 0.0
    for i, speaker in enumerate(speakers, start=1):
        beats.append(
            TemporalBeat(
                beat_id=f"dialogue_{i}",
                order=i * 2 - 1,
                kind="DIALOGUE_EVENT",
                authority_source_type="DialogueEvent",
                authority_source_key=f"turn_{i}",
                active_speaker_key=speaker,
                feasibility_window_sec=(t, t + 1.0),
                description=f"turn {i}",
            )
        )
        t += 1.0
        beats.append(
            TemporalBeat(
                beat_id=f"handoff_{i}",
                order=i * 2,
                kind="SPEAKER_HANDOFF",
                duration_kind="SUSTAINED",
                authority_source_type="ReactionBeat",
                authority_source_key=f"handoff_{i}",
                active_speaker_key=speaker,
                feasibility_window_sec=(t, t + 0.5),
                description=f"mouth closes after turn {i}",
            )
        )
        t += 0.5
    return TemporalPerformancePlan(target_duration_sec=t, beats=tuple(beats))


def test_a_to_b_dialogue_beats_preserve_order() -> None:
    plan = _multi_turn_plan(speakers=("CHARACTER_A", "CHARACTER_B"))
    packet = project_composition_packet_from_temporal_plan(
        plan,
        task_role="START",
        has_audio_reference=True,
        style="s",
        location_environment="l",
        continuity_intent="c",
        camera_intent="cam",
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent="s",
        music_intent="N/A",
        ending_state_intent="e",
    )
    assert [e.placeholder for e in packet.dialogue_events] == [
        "[[DIALOGUE_EVENT_1]]",
        "[[DIALOGUE_EVENT_2]]",
    ]
    draft = default_fake_draft(packet)
    assert validate_prompt_draft(draft, packet) == ()


def test_a_to_b_to_a_reuses_same_speaker_key_for_returning_speaker() -> None:
    plan = _multi_turn_plan(speakers=("CHARACTER_A", "CHARACTER_B", "CHARACTER_A"))
    packet = project_composition_packet_from_temporal_plan(
        plan,
        task_role="START",
        has_audio_reference=True,
        style="s",
        location_environment="l",
        continuity_intent="c",
        camera_intent="cam",
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent="s",
        music_intent="N/A",
        ending_state_intent="e",
    )
    assert [d.speaker_key for d in packet.dialogue_events] == [
        "CHARACTER_A",
        "CHARACTER_B",
        "CHARACTER_A",
    ]
    draft = default_fake_draft(packet)
    assert validate_prompt_draft(draft, packet) == ()


# --- FAST rate: no oversized model-facing speaking window ------------------


def test_fast_rate_shortens_backend_window_without_producing_dialogue_duration_range() -> None:
    """Backend feasibility window shrinks under a faster rate; the saved
    time reallocates to an existing authorized non-speech beat -- the
    finalized prompt must never contain a numeric dialogue-duration range
    regardless of rate (this is the structural fix for the confirmed V1/V2
    DIALOGUE_EXTRA hypothesis)."""
    natural_plan = _r1_temporal_plan()
    fast_dialogue = natural_plan.beats[1].model_copy(update={"feasibility_window_sec": (0.7, 1.7)})
    fast_reaction = natural_plan.beats[2].model_copy(update={"feasibility_window_sec": (1.7, 4.0)})
    fast_plan = _r1_temporal_plan(
        beats=(natural_plan.beats[0], fast_dialogue, fast_reaction, natural_plan.beats[3])
    )
    assert evaluate_temporal_event_coverage(fast_plan).covered is True
    packet = _r1_target1_packet(plan=fast_plan)
    draft = default_fake_draft(packet)
    final_text = finalize_prompt_draft(
        draft,
        subject_definitions_text="<Subject 1> is Luca...",
        retention_analysis_text="x",
        character_placeholder_values={"CHARACTER_A": "Luca", "CHARACTER_B": "Alberto"},
        dialogue_placeholder_values={
            "DIALOGUE_EVENT_1": "<Subject 1> (S1) says: <d>[English] I kept the old compass.</d>"
        },
    )
    import re

    assert not re.search(r"\d+\.\d+s\s*-\s*\d+\.\d+s", final_text)  # no "0.35s-3.95s"-shaped range
    assert (
        "0.7" not in final_text and "1.7" not in final_text
    )  # raw feasibility numbers never serialized


# --- T2-H0A split verification: required security regressions ------------


def _finalize_kwargs(packet: PromptCompositionPacket, draft: PromptDraft) -> dict[str, Any]:
    return dict(
        subject_definitions_text="<Subject 1> is Luca... <Subject 2> is Alberto...",
        retention_analysis_text="<Subject 1>: fully_preserved...\n<Subject 2>: fully_preserved...",
        character_placeholder_values={"CHARACTER_A": "Luca", "CHARACTER_B": "Alberto"},
        dialogue_placeholder_values={
            event.placeholder.strip("[]"): (
                f"<Subject 1> (S1) <Audio 1> says: <d>[{event.language}] "
                f"I kept the old compass beside me through storms.</d>"
            )
            for event in packet.dialogue_events
        },
    )


def test_q2c3_shaped_fake_draft_attack_fails() -> None:
    real_packet = _r1_target1_packet()
    real_draft = default_fake_draft(real_packet)
    real_final_prompt = finalize_prompt_draft(
        real_draft, **_finalize_kwargs(real_packet, real_draft)
    )

    fake_final_prompt = (
        "subject_definitions:\nHAND-AUTHORED SHADOW PROMPT\n\n"
        "summary:\n[reference generation] fabricated\n\n"
        "retention_analysis:\nfabricated\n\n"
        "detailed_description:\nfabricated <d>[English] fabricated line</d>\n\n"
        "overall_soundscape:\nfabricated\n\nnon_diegetic_music:\nN/A"
    )

    result = verify_v3_prompt_origin(
        frozen_draft=real_draft,
        frozen_packet=real_packet,
        current_authority_packet=real_packet,
        candidate_final_prompt=fake_final_prompt,
        **_finalize_kwargs(real_packet, real_draft),
    )
    assert result.server_compiler_origin == "FAIL"
    assert result.server_refinalized_prompt_sha256 != result.candidate_final_prompt_sha256

    honest_result = verify_v3_prompt_origin(
        frozen_draft=real_draft,
        frozen_packet=real_packet,
        current_authority_packet=real_packet,
        candidate_final_prompt=real_final_prompt,
        **_finalize_kwargs(real_packet, real_draft),
    )
    assert honest_result.server_compiler_origin == "PASS"


def test_authority_invalidation_attack_fails() -> None:
    packet_a = _r1_target1_packet()
    draft_a = default_fake_draft(packet_a)
    final_prompt_a = finalize_prompt_draft(draft_a, **_finalize_kwargs(packet_a, draft_a))

    packet_b = _r1_target1_packet(camera_intent="A completely different camera instruction.")

    result = verify_v3_prompt_origin(
        frozen_draft=draft_a,
        frozen_packet=packet_a,
        current_authority_packet=packet_b,
        candidate_final_prompt=final_prompt_a,
        **_finalize_kwargs(packet_a, draft_a),
    )
    assert result.authority_change_detected is True
    assert result.server_compiler_origin == "FAIL"


def test_temporal_plan_reorder_invalidates_frozen_draft() -> None:
    """Directive Sec. 42: changing beat order (a temporal-plan-level
    authority change) must invalidate a previously frozen draft, detected
    via temporal_plan_change_detected folded into the same packet hash."""
    plan_a = _r1_temporal_plan()
    packet_a = _r1_target1_packet(plan=plan_a)
    draft_a = default_fake_draft(packet_a)
    final_prompt_a = finalize_prompt_draft(draft_a, **_finalize_kwargs(packet_a, draft_a))

    # Same dialogue/camera/references, but the listener-reaction and
    # ending-state windows swap -- a pure temporal-plan change.
    beats = list(plan_a.beats)
    beats[2], beats[3] = (
        beats[3].model_copy(update={"order": 3, "beat_id": "listener_reaction"}),
        beats[2].model_copy(update={"order": 4, "beat_id": "ending_state"}),
    )
    plan_b = _r1_temporal_plan(beats=tuple(beats))
    packet_b = _r1_target1_packet(plan=plan_b)

    result = verify_v3_prompt_origin(
        frozen_draft=draft_a,
        frozen_packet=packet_a,
        current_authority_packet=packet_b,
        candidate_final_prompt=final_prompt_a,
        **_finalize_kwargs(packet_a, draft_a),
    )
    assert result.temporal_plan_change_detected is True
    assert result.server_compiler_origin == "FAIL"


# --------------------------------------------------------------------------
# REAL-PATH: project_temporal_performance_plan_from_clip_spec /
# compose_v3_execution_prompt -- exercises the actual ClipSpec -> Temporal-
# PerformancePlan projector (reusing the REAL
# production.speech_contract.build_dialogue_timing_budget backend timing
# authority, not a synthetic fixture) and the real end-to-end V3 pipeline a
# Candidate-generation request would call. Uses real ClipSpec/DialogueTurn/
# SpeakerBinding instances -- arbitrary Character names, no Luca/Alberto in
# any assertion (the R1-shaped fixtures above use Luca/Alberto only because
# that's R1's actual real data; these are the generic-architecture proof).
# --------------------------------------------------------------------------


def _two_speaker_spec(*, with_listener_behavior: bool = True) -> ClipSpec:
    bindings = (
        SpeakerBinding(
            speaker_key="zara",
            subject_index=1,
            character_label="Zara",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="mo",
            subject_index=2,
            character_label="Mo",
            picture_slot_indexes=(2,),
            audio_slot_index=2,
        ),
    )
    turns = (
        DialogueTurn(
            order=1,
            speaker_key="zara",
            language="English",
            text="I kept the old compass beside me through storms.",
            listener_behavior="Mo watches with relaxed closed lips."
            if with_listener_behavior
            else "",
        ),
    )
    return ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara shares an honest account with Mo.",
        style="Stylized 3D animation, late golden-hour light.",
        continuity="Remain in the same harbor geography with the same clothing, props, and environment.",
        camera="A restrained medium two-shot holding both subjects readable.",
        actions="Zara gestures toward the harbor.",
        audio="Harbor water and light wind.",
        ending_state="Zara and Mo settle into the ending composition.",
        bindings=bindings,
        dialogue_turns=turns,
    )


_CHAR_KEYS = {"zara": "CHARACTER_A", "mo": "CHARACTER_B"}


def test_real_projector_produces_covered_plan_from_real_clip_spec() -> None:
    spec = _two_speaker_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    # Every beat traces to real ClipSpec/DialogueTurn authority -- not
    # invented. Includes the causally-required ACTIVE_SPEAKER_CLOSURE beat
    # (plan directive Sec. 5/8/9) between the dialogue event and the
    # listener reaction.
    assert [b.authority_source_type for b in plan.beats] == [
        "ClipSpec",
        "DialogueTurn",
        "DialogueTurn",
        "DialogueTurn",
        "ClipSpec.ending_state",
    ]
    assert [b.kind for b in plan.beats] == [
        "OPENING_STATE",
        "DIALOGUE_EVENT",
        "ACTIVE_SPEAKER_CLOSURE",
        "SETTLE_HOLD",
        "ENDING_STATE",
    ]
    coverage = evaluate_temporal_event_coverage(plan)
    assert coverage.covered is True, coverage.uncovered_intervals


def test_real_projector_short_dialogue_with_real_reaction_coverage_passes() -> None:
    """Directive Sec. 12: short dialogue is fine given real authorized
    surrounding coverage (here: the turn's own real `listener_behavior`
    field) -- not automatically insufficient merely because it's short."""
    spec = _two_speaker_spec(with_listener_behavior=True)
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    assert evaluate_temporal_event_coverage(plan).covered is True


def test_real_projector_short_dialogue_no_post_dialogue_coverage_replans() -> None:
    """The exact original DIALOGUE_EXTRA shape as a real negative case:
    short dialogue with NOTHING authorized to cover the remaining dramatic
    duration -> TEMPORAL_PERFORMANCE_REPLAN_REQUIRED, not Composer filler."""
    spec = _two_speaker_spec(with_listener_behavior=False)
    # Manually strip the reaction/ending beats a real under-specified plan
    # would produce by truncating the target duration's tail coverage --
    # simulate this by building the plan then dropping its trailing beats.
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    truncated = TemporalPerformancePlan(
        target_duration_sec=plan.target_duration_sec,
        beats=plan.beats[:2],
    )
    coverage = evaluate_temporal_event_coverage(truncated)
    assert coverage.covered is False
    assert coverage.reason == "INSUFFICIENT_TEMPORAL_EVENT_COVERAGE"


def test_real_projector_over_budget_dialogue_raises_long_dialogue_replan() -> None:
    """Real gap found and fixed this pass: build_dialogue_timing_budget's
    real BLOCK status (dialogue text too long for the available speech
    budget) was previously ignored by the V3 projector -- it would freeze
    an over-budget TemporalPerformancePlan silently. This must instead
    raise the SAME LongDialogueReplanRequired signal speech_contract's own
    sentence-boundary splitter uses, never a silent truncation risk."""
    from h3_studio.production.speech_contract import LongDialogueReplanRequired

    spec = _two_speaker_spec()
    with pytest.raises(LongDialogueReplanRequired) as excinfo:
        project_temporal_performance_plan_from_clip_spec(
            spec,
            # Far too little footage for the real authored dialogue text.
            effective_new_footage_sec=0.5,
            character_key_by_speaker=_CHAR_KEYS,
        )
    assert excinfo.value.reason == "DIALOGUE_DURATION_OVER_BUDGET"
    assert excinfo.value.unsafe_text


class _CallCountingComposer:
    """Spy composer (directive Sec. 11): asserts the Composer is never
    invoked when the pre-composition coverage gate fails."""

    def __init__(self) -> None:
        self.call_count = 0

    async def compose(
        self, packet: PromptCompositionPacket, *, repair_errors: tuple[str, ...] = ()
    ) -> PromptDraft:
        self.call_count += 1
        return default_fake_draft(packet)


@pytest.mark.asyncio
async def test_real_path_replan_required_never_calls_composer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercises ``compose_v3_execution_prompt``'s actual guarded call path
    (not a reimplementation of it): the real projector always closes
    coverage by construction (its ending beat spans cursor..target_duration),
    so an insufficient-coverage plan is simulated the same way the dedicated
    coverage test above does -- by truncating a real projected plan -- and
    injected via monkeypatch so the SPY composer sits on the real, unmodified
    `compose_v3_execution_prompt` code path."""
    import h3_studio.planning.prompt_composition_v3 as v3_module

    spec = _two_speaker_spec(with_listener_behavior=False)
    real_plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    truncated_plan = TemporalPerformancePlan(
        target_duration_sec=real_plan.target_duration_sec,
        beats=real_plan.beats[:2],
    )
    monkeypatch.setattr(
        v3_module,
        "project_temporal_performance_plan_from_clip_spec",
        lambda *a, **kw: truncated_plan,
    )
    spy = _CallCountingComposer()
    with pytest.raises(TemporalPerformanceReplanRequired):
        await v3_module.compose_v3_execution_prompt(
            spec,
            composer=spy,
            composer_policy_text="TIMELINE_FIRST_POLICY_V1",
            effective_new_footage_sec=5.17,
            character_key_by_speaker=_CHAR_KEYS,
            speaker_audio_tags={"zara": "<Audio 1>"},
        )
    assert spy.call_count == 0


@pytest.mark.asyncio
async def test_real_path_compose_v3_execution_prompt_end_to_end() -> None:
    spec = _two_speaker_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert "subject_definitions:" in result.text
    assert "<d>[English] I kept the old compass beside me through storms.</d>" in result.text
    assert result.text.count("<d>") == 1
    # No model-facing dialogue-duration range anywhere in the final prompt
    # (the confirmed V1/V2 DIALOGUE_EXTRA hypothesis) -- the backend
    # feasibility window used to build the plan never reaches the prose.
    import re as _re

    assert not _re.search(r"\d+(?:\.\d+)?s\s*-\s*\d+(?:\.\d+)?s", result.text)
    assert result.frozen.first_composition_pass is True
    assert result.sha256 == result.frozen.final_prompt_sha256


@pytest.mark.asyncio
async def test_real_path_same_semantic_authority_reproduces_identical_frozen_sha() -> None:
    """Same-semantic reroll proof (directive Sec. 17): identical typed
    authority run through the real pipeline twice (as a fresh Candidate-
    generation attempt would for a stochastic H3-seed-only reroll) must
    reproduce byte-identical TemporalPlan/CompositionPacket/FINAL_H3_PROMPT
    SHA256s -- the deterministic halves of this pipeline never vary."""
    spec = _two_speaker_spec()
    kwargs: dict[str, Any] = dict(
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    result_a = await compose_v3_execution_prompt(spec, **kwargs)
    result_b = await compose_v3_execution_prompt(spec, **kwargs)
    assert result_a.sha256 == result_b.sha256
    assert (
        result_a.frozen.temporal_plan_canonical_sha256
        == result_b.frozen.temporal_plan_canonical_sha256
    )
    assert (
        result_a.frozen.composition_packet_canonical_sha256
        == result_b.frozen.composition_packet_canonical_sha256
    )


@pytest.mark.asyncio
async def test_real_path_authority_change_invalidates_frozen_composition() -> None:
    """Directive Sec. 18: a genuine authority change (here: the authored
    camera intent) must produce a different TemporalPlan/CompositionPacket/
    FINAL_H3_PROMPT SHA256 -- the frozen artifact from the OLD authority is
    never silently reused for the NEW authority."""
    spec_a = _two_speaker_spec()
    spec_b = spec_a.model_copy(update={"camera": "A slow push-in on both subjects."})
    kwargs: dict[str, Any] = dict(
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    result_a = await compose_v3_execution_prompt(spec_a, **kwargs)
    result_b = await compose_v3_execution_prompt(spec_b, **kwargs)
    assert (
        result_a.frozen.composition_packet_canonical_sha256
        != result_b.frozen.composition_packet_canonical_sha256
    )
    assert result_a.sha256 != result_b.sha256
    # H0A-style check: verifying result_a's frozen draft against spec_b's
    # freshly-reprojected current authority must FAIL (authority changed).
    origin = verify_v3_prompt_origin(
        frozen_draft=result_a.frozen.frozen_draft,
        frozen_packet=result_a.frozen.frozen_packet,
        current_authority_packet=result_b.frozen.frozen_packet,
        candidate_final_prompt=result_a.text,
        subject_definitions_text=result_a.frozen.subject_definitions_text,
        retention_analysis_text=result_a.frozen.retention_analysis_text,
        character_placeholder_values=result_a.frozen.character_placeholder_values,
        dialogue_placeholder_values=result_a.frozen.dialogue_placeholder_values,
    )
    assert origin.server_compiler_origin == "FAIL"
    assert origin.authority_change_detected is True


@pytest.mark.asyncio
async def test_real_path_multi_turn_a_b_a_arbitrary_characters() -> None:
    """A -> B -> A handoff through the real projector with arbitrary
    (non-Luca/Alberto) Characters -- no screen-side identity inference,
    speaker identity resolved purely from character_key_by_speaker."""
    bindings = (
        SpeakerBinding(
            speaker_key="p1",
            subject_index=1,
            character_label="Kira",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="p2",
            subject_index=2,
            character_label="Denny",
            picture_slot_indexes=(2,),
            audio_slot_index=2,
        ),
    )
    turns = (
        DialogueTurn(
            order=1,
            speaker_key="p1",
            language="English",
            text="We should turn back now.",
            listener_behavior="Denny frowns, considering.",
        ),
        DialogueTurn(
            order=2,
            speaker_key="p2",
            language="English",
            text="Not yet, I can still see the trail.",
            listener_behavior="Kira crosses her arms, unconvinced.",
        ),
        DialogueTurn(
            order=3,
            speaker_key="p1",
            language="English",
            text="Fine, ten more minutes.",
            listener_behavior="Denny nods and starts walking.",
        ),
    )
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira and Denny debate the route.",
        style="Stylized 3D animation.",
        continuity="Remain on the same forest trail.",
        camera="Static two-shot.",
        actions="Kira stops and turns to face Denny.",
        audio="Wind through the trees.",
        ending_state="Both continue walking down the trail.",
        bindings=bindings,
        dialogue_turns=turns,
    )
    char_keys = {"p1": "CHARACTER_A", "p2": "CHARACTER_B"}
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=12.0,
        character_key_by_speaker=char_keys,
    )
    dialogue_beats = plan.dialogue_beats_in_order()
    assert [b.active_speaker_key for b in dialogue_beats] == [
        "CHARACTER_A",
        "CHARACTER_B",
        "CHARACTER_A",
    ]
    assert evaluate_temporal_event_coverage(plan).covered is True

    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=12.0,
        character_key_by_speaker=char_keys,
        speaker_audio_tags={"p1": "<Audio 1>", "p2": "<Audio 2>"},
    )
    assert result.text.count("<d>") == 3
    assert "We should turn back now." in result.text
    assert "Not yet, I can still see the trail." in result.text
    assert "Fine, ten more minutes." in result.text


def test_real_path_projector_rejects_no_dialogue_spec() -> None:
    """The SPEECH-mode projector must fail closed (never silently produce
    an empty/degenerate plan) for a zero-dialogue ClipSpec -- NO_DIALOGUE
    Clips are explicitly out of scope for this projector (a separate
    zero-vocal projection path, not implemented this pass; see the fork's
    final report for this honestly-scoped gap)."""
    bindings = (
        SpeakerBinding(
            speaker_key="p1",
            subject_index=1,
            character_label="Kira",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
    )
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira walks alone.",
        style="Stylized 3D animation.",
        continuity="Remain on the trail.",
        camera="Static shot.",
        actions="Kira walks along the trail.",
        audio="Wind through the trees.",
        ending_state="Kira continues walking.",
        bindings=bindings,
        dialogue_turns=(),
    )
    with pytest.raises(ValueError, match="at least one dialogue_turn"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker={"p1": "CHARACTER_A"},
        )


# --------------------------------------------------------------------------
# adapt_v3_result_to_h3_execution_prompt_result -- the real-path adapter
# that lets every existing H3ExecutionPromptResult consumer
# (validate_execution_prompt_temporal_leak, evaluate_h3_prompt_semantic_
# coverage, PromptMaster.validate_dialogue_parity, etc.) work unmodified
# for a V3 Candidate.
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_adapter_produces_valid_h3_execution_prompt_result_single_turn() -> None:
    spec = _two_speaker_spec()
    v3_result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    adapted = adapt_v3_result_to_h3_execution_prompt_result(spec, v3_result)
    assert isinstance(adapted, H3ExecutionPromptResult)
    assert adapted.text == v3_result.text
    assert adapted.sha256 == v3_result.sha256
    assert adapted.mode == "SPEECH"
    assert adapted.active_speakers == ("zara",)
    assert adapted.active_audio_slots == (1,)
    assert set(adapted.sections) == {
        "subject_definitions",
        "summary",
        "retention_analysis",
        "detailed_description",
        "overall_soundscape",
        "non_diegetic_music",
    }
    expected_dialogue_sha256 = hashlib.sha256(
        b"I kept the old compass beside me through storms."
    ).hexdigest()
    assert adapted.dialogue_sha256 == expected_dialogue_sha256
    # dialogue_occurrences keys are the real compiler's own per-turn-text
    # sha256 (see validate_dialogue_occurrences) -- exactly one occurrence.
    assert list(adapted.dialogue_occurrences.values()) == [1]


@pytest.mark.asyncio
async def test_adapter_produces_valid_h3_execution_prompt_result_multi_turn() -> None:
    bindings = (
        SpeakerBinding(
            speaker_key="p1",
            subject_index=1,
            character_label="Kira",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="p2",
            subject_index=2,
            character_label="Denny",
            picture_slot_indexes=(2,),
            audio_slot_index=2,
        ),
    )
    turns = (
        DialogueTurn(
            order=1,
            speaker_key="p1",
            language="English",
            text="We should turn back now.",
            listener_behavior="Denny frowns, considering.",
        ),
        DialogueTurn(
            order=2,
            speaker_key="p2",
            language="English",
            text="Not yet, I can still see the trail.",
            listener_behavior="Kira crosses her arms, unconvinced.",
        ),
        DialogueTurn(
            order=3,
            speaker_key="p1",
            language="English",
            text="Fine, ten more minutes.",
            listener_behavior="Denny nods and starts walking.",
        ),
    )
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira and Denny debate the route.",
        style="Stylized 3D animation.",
        continuity="Remain on the same forest trail.",
        camera="Static two-shot.",
        actions="Kira stops and turns to face Denny.",
        audio="Wind through the trees.",
        ending_state="Both continue walking down the trail.",
        bindings=bindings,
        dialogue_turns=turns,
    )
    char_keys = {"p1": "CHARACTER_A", "p2": "CHARACTER_B"}
    v3_result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=12.0,
        character_key_by_speaker=char_keys,
        speaker_audio_tags={"p1": "<Audio 1>", "p2": "<Audio 2>"},
    )
    adapted = adapt_v3_result_to_h3_execution_prompt_result(spec, v3_result)
    assert adapted.active_speakers == ("p1", "p2")
    assert adapted.active_audio_slots == (1, 2)
    assert len(adapted.dialogue_occurrences) == 3
    assert list(adapted.dialogue_occurrences.values()) == [1, 1, 1]
    expected_dialogue_sha256 = hashlib.sha256(
        "\n".join(t.text for t in turns).encode("utf-8")
    ).hexdigest()
    assert adapted.dialogue_sha256 == expected_dialogue_sha256


@pytest.mark.asyncio
async def test_adapter_reuses_real_compiler_dialogue_integrity_check_and_fails_closed() -> None:
    """The adapter must fail the exact same way the real V1/V2 compiler
    would on a corrupted/duplicated dialogue block -- it reuses
    validate_dialogue_occurrences rather than re-deriving a looser check,
    so a hand-corrupted V3 text (simulating a hypothetical future
    finalizer bug) is still caught, not silently adapted into a
    same-shaped-but-wrong H3ExecutionPromptResult."""
    from h3_studio.planning.h3_execution_prompt import H3PromptCompilationError

    spec = _two_speaker_spec()
    v3_result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    corrupted_text = (
        v3_result.text
        + "\n\n"
        + ("<d>[English] I kept the old compass beside me through storms.</d>")
    )
    corrupted = v3_result.model_copy(update={"text": corrupted_text})
    with pytest.raises(H3PromptCompilationError):
        adapt_v3_result_to_h3_execution_prompt_result(spec, corrupted)


# --------------------------------------------------------------------------
# V3_REAL_COMPOSER_BASELINE_1 defect fixes: single-owner dialogue-event
# finalization, bare-internal-identifier rejection, backend-control-plane
# language rejection, </d> punctuation, and causally-correct speaker
# closure ordering.
# --------------------------------------------------------------------------


def test_dialogue_segment_with_extra_prose_is_rejected() -> None:
    """A dialogue-beat segment must be EXACTLY its placeholder -- no
    'says'/'delivers'/'authorized line' wrapping (the real
    V3_REAL_COMPOSER_BASELINE_1 defect: 'CHARACTER_1 delivers the
    authorized line [[DIALOGUE_EVENT_1]].')."""
    packet = _r1_target1_packet()
    draft = PromptDraft(
        summary_text="[reference generation + audio reference] test.",
        beat_segments=(
            BeatSegment(
                beat_ids=("opening_gesture",), text="[[CHARACTER_A]] gestures toward the harbor."
            ),
            BeatSegment(
                beat_ids=("dialogue_1",),
                text="Then, [[CHARACTER_A]] delivers the authorized line [[DIALOGUE_EVENT_1]].",
            ),
            BeatSegment(beat_ids=("listener_reaction",), text="[[CHARACTER_B]] listens."),
            BeatSegment(beat_ids=("ending_state",), text="Both settle."),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    errors = validate_prompt_draft(draft, packet)
    assert any(error.startswith("DIALOGUE_BEAT_PLACEHOLDER_ONLY") for error in errors)
    assert any(error.startswith("NO_BACKEND_CONTROL_PLANE_PROSE") for error in errors)


def test_dialogue_segment_placeholder_only_passes() -> None:
    packet = _r1_target1_packet()
    draft = PromptDraft(
        summary_text="[reference generation + audio reference] test.",
        beat_segments=(
            BeatSegment(
                beat_ids=("opening_gesture",), text="[[CHARACTER_A]] gestures toward the harbor."
            ),
            BeatSegment(beat_ids=("dialogue_1",), text="[[DIALOGUE_EVENT_1]]"),
            BeatSegment(beat_ids=("listener_reaction",), text="[[CHARACTER_B]] listens."),
            BeatSegment(beat_ids=("ending_state",), text="Both settle."),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    assert validate_prompt_draft(draft, packet) == ()


def test_bare_internal_character_identifier_rejected() -> None:
    """The real defect: raw CHARACTER_1/CHARACTER_2 (no [[ ]] brackets)
    survived into the composer's draft and therefore into the final
    prompt, because the finalizer's placeholder substitution only matches
    bracketed tokens."""
    packet = _r1_target1_packet()
    draft = PromptDraft(
        summary_text="CHARACTER_A gestures and speaks while CHARACTER_B listens.",
        beat_segments=(
            BeatSegment(beat_ids=packet.authoritative_beat_id_sequence()[:1], text="setup"),
            BeatSegment(beat_ids=("dialogue_1",), text="[[DIALOGUE_EVENT_1]]"),
            BeatSegment(beat_ids=packet.authoritative_beat_id_sequence()[2:], text="settle"),
        ),
        soundscape_text=packet.soundscape_intent,
        music_text=packet.music_intent,
    )
    errors = validate_prompt_draft(draft, packet)
    assert any(
        error.startswith("NO_PLAIN_INTERNAL_CHARACTER_IDENTIFIER:summary_text:CHARACTER_A")
        for error in errors
    )


def test_finalizer_strips_redundant_punctuation_after_closed_d_tag() -> None:
    """</d>. must not appear when the authorized dialogue text already
    ends with terminal punctuation -- defense-in-depth on top of the
    structural dialogue-placeholder-only fix."""
    dialogue_value = (
        "<Subject 1> (S1) <Audio 1> says: "
        "<d>[English] I kept the old compass beside me through storms.</d>"
    )
    final_text = finalize_prompt_draft(
        PromptDraft(
            summary_text="Quiet harbor moment.",
            beat_segments=(
                BeatSegment(beat_ids=("dialogue_1",), text="[[DIALOGUE_EVENT_1]]"),
                BeatSegment(beat_ids=("ending_state",), text="Both settle."),
            ),
            soundscape_text="Harbor water.",
            music_text="N/A",
        ),
        subject_definitions_text="<Subject 1> is Luca...",
        retention_analysis_text="<Subject 1>: fully_preserved...",
        character_placeholder_values={},
        dialogue_placeholder_values={"DIALOGUE_EVENT_1": dialogue_value},
    )
    assert "</d>." not in final_text
    assert dialogue_value in final_text


def test_evaluate_v3_final_prompt_gates_catches_unresolved_identifier_and_control_plane_language() -> (
    None
):
    from h3_studio.planning.prompt_composition_v3 import evaluate_v3_final_prompt_gates

    dirty = (
        "summary:\nCHARACTER_1 delivers the authorized line to CHARACTER_2.\n\n"
        "detailed_description:\n<d>[English] hi</d>.\n"
    )
    errors = evaluate_v3_final_prompt_gates(dirty)
    assert "UNRESOLVED_INTERNAL_IDENTIFIER_COUNT" in errors
    assert "BACKEND_CONTROL_PLANE_LANGUAGE" in errors
    assert "NO_EXTRA_POST_D_TAG_PUNCTUATION" in errors

    clean = (
        "summary:\nA quiet harbor moment.\n\ndetailed_description:\n[Shot 1] <d>[English] hi</d>\n"
    )
    assert evaluate_v3_final_prompt_gates(clean) == ()


def test_real_projector_speaker_closure_precedes_listener_reaction() -> None:
    """Causally correct order (plan directive Sec. 5/8/9): once the finite
    DIALOGUE_EVENT ends, ACTIVE_SPEAKER_CLOSURE must appear BEFORE the
    listener-reaction beat -- not deferred to the end of the Clip."""
    spec = _two_speaker_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    kinds = [b.kind for b in plan.beats]
    dialogue_index = kinds.index("DIALOGUE_EVENT")
    closure_index = kinds.index("ACTIVE_SPEAKER_CLOSURE")
    reaction_index = next(
        i for i, k in enumerate(kinds) if k in ("LISTENER_REACTION", "SPEAKER_HANDOFF", "SETTLE_HOLD")
    )
    assert dialogue_index < closure_index < reaction_index
    closure_beat = plan.beats[closure_index]
    assert closure_beat.active_speaker_key == "CHARACTER_A"
    assert closure_beat.authority_source_type == "DialogueTurn"


def test_real_projector_closure_beat_description_uses_bracket_syntax() -> None:
    """The closure beat's description feeds ActionBeatMeta.description,
    which a Composer (fake or real) may echo verbatim into a segment --
    it must never contain a bare internal identifier."""
    spec = _two_speaker_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    closure_beat = next(b for b in plan.beats if b.kind == "ACTIVE_SPEAKER_CLOSURE")
    assert "[[CHARACTER_A]]" in closure_beat.description
    import re as _re

    assert not _re.search(r"(?<!\[)\bCHARACTER_A\b(?!\]\])", closure_beat.description)


def test_default_fake_draft_passes_strict_gates_with_closure_beat() -> None:
    """The fake composer's own default draft must stay valid under the
    new stricter gates (dialogue-placeholder-only, no bare identifiers)
    once the projector emits a real ACTIVE_SPEAKER_CLOSURE beat."""
    spec = _two_speaker_spec()
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
    )
    packet = project_composition_packet_from_temporal_plan(
        plan,
        task_role="START",
        has_audio_reference=True,
        style="test",
        location_environment="harbor",
        continuity_intent="same",
        camera_intent="static",
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent="water",
        music_intent="N/A",
        ending_state_intent="settle",
    )
    draft = default_fake_draft(packet)
    assert validate_prompt_draft(draft, packet) == ()


@pytest.mark.asyncio
async def test_real_path_end_to_end_final_prompt_passes_final_gates() -> None:
    """The real end-to-end pipeline's own finalized output must clear
    evaluate_v3_final_prompt_gates -- proves compose_v3_execution_prompt's
    internal fail-closed check is satisfiable by real fixture data, not
    just theoretically defined."""
    from h3_studio.planning.prompt_composition_v3 import evaluate_v3_final_prompt_gates

    spec = _two_speaker_spec()
    v3_result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert evaluate_v3_final_prompt_gates(v3_result.text) == ()
    assert "</d>." not in v3_result.text
    assert "CHARACTER_A" not in v3_result.text
    assert "CHARACTER_B" not in v3_result.text


@pytest.mark.asyncio
async def test_real_path_final_prompt_has_exactly_one_untimestamped_shot_marker() -> None:
    """Plan directive Sec. 4-5: an ordinary single-shot target's
    detailed_description opens with a bare "[Shot 1]" (no timestamp) --
    never an invented [Shot 2], never a timestamped first shot."""
    spec = _two_speaker_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert result.text.count("[Shot 1]") == 1
    assert "[Shot 2]" not in result.text
    assert "At " not in result.text.split("detailed_description:")[1].split("\n\n")[0]


def test_evaluate_v3_final_prompt_gates_shot_grammar() -> None:
    from h3_studio.planning.prompt_composition_v3 import evaluate_v3_final_prompt_gates

    missing = "subject_definitions:\nx\n\nsummary:\nx\n\nretention_analysis:\nx\n\ndetailed_description:\nNo shot marker here.\n\noverall_soundscape:\nx\n\nnon_diegetic_music:\nN/A"
    assert "FIRST_SHOT_MARKER_PRESENT" in evaluate_v3_final_prompt_gates(missing)

    timestamped = missing.replace(
        "No shot marker here.", "[Shot 1] At 00:00.000, something happens."
    )
    assert "FIRST_SHOT_HAS_NO_TIMESTAMP" in evaluate_v3_final_prompt_gates(timestamped)

    invented_second = missing.replace(
        "No shot marker here.", "[Shot 1] Something happens. [Shot 2] Something else."
    )
    assert "SHOT_COUNT_MATCHES_RESOLVED_CAMERA_AUTHORITY" in evaluate_v3_final_prompt_gates(
        invented_second
    )

    clean = missing.replace("No shot marker here.", "[Shot 1] Something happens.")
    assert evaluate_v3_final_prompt_gates(clean) == ()


def _r1_two_shot_plan() -> TemporalPerformancePlan:
    """Same R1 beats, but the opening+dialogue happen in Shot 1 and the
    listener-reaction+ending happen in a real Shot 2 starting at the
    reaction beat's own feasibility-window start (2.85s) -- a genuine
    camera cut, not an invented one."""
    base = _r1_temporal_plan()
    beats = list(base.beats)
    beats[2] = beats[2].model_copy(update={"shot_index": 2, "shot_cut_at_sec": 2.85})
    beats[3] = beats[3].model_copy(update={"shot_index": 2})
    return TemporalPerformancePlan(target_duration_sec=base.target_duration_sec, beats=tuple(beats))


def test_temporal_plan_shot_sequence_requires_cut_timestamp_on_first_beat_of_new_shot() -> None:
    base = _r1_temporal_plan()
    beats = list(base.beats)
    beats[2] = beats[2].model_copy(update={"shot_index": 2})  # no shot_cut_at_sec
    with pytest.raises(ValidationError):
        TemporalPerformancePlan(target_duration_sec=base.target_duration_sec, beats=tuple(beats))


def test_temporal_plan_shot_sequence_rejects_skipped_shot_number() -> None:
    base = _r1_temporal_plan()
    beats = list(base.beats)
    beats[2] = beats[2].model_copy(update={"shot_index": 3, "shot_cut_at_sec": 2.85})
    with pytest.raises(ValidationError):
        TemporalPerformancePlan(target_duration_sec=base.target_duration_sec, beats=tuple(beats))


def test_temporal_plan_shot_sequence_rejects_cut_on_non_first_beat_of_shot() -> None:
    plan = _r1_two_shot_plan()
    beats = list(plan.beats)
    beats[3] = beats[3].model_copy(update={"shot_cut_at_sec": 3.5})  # 2nd beat of shot 2
    with pytest.raises(ValidationError):
        TemporalPerformancePlan(target_duration_sec=plan.target_duration_sec, beats=tuple(beats))


def test_compute_shot_boundaries_derives_two_shots_from_plan() -> None:
    from h3_studio.planning.prompt_composition_v3 import compute_shot_boundaries

    plan = _r1_two_shot_plan()
    boundaries = compute_shot_boundaries(plan)
    assert [b.shot_index for b in boundaries] == [1, 2]
    assert boundaries[0].first_beat_id == "opening_gesture"
    assert boundaries[0].cut_at_sec is None
    assert boundaries[1].first_beat_id == "listener_reaction"
    assert boundaries[1].cut_at_sec == 2.85
    assert plan.shot_count() == 2


def test_real_shot_transition_produces_two_shot_markers_with_correct_timestamp() -> None:
    """Plan directive Sec. 10-11: a real camera cut produces a second,
    timestamped [Shot N] marker; dialogue before the cut and the
    listener-reaction/ending after it land in the correct shot; the
    single-shot default behavior (previous test) stays untouched."""
    plan = _r1_two_shot_plan()
    packet = _r1_target1_packet(plan=plan)
    draft = default_fake_draft(packet)
    errors = validate_prompt_draft(draft, packet)
    assert errors == ()

    final_text = finalize_prompt_draft(
        draft,
        subject_definitions_text="x",
        retention_analysis_text="x",
        character_placeholder_values={"CHARACTER_A": "<Subject 1>", "CHARACTER_B": "<Subject 2>"},
        dialogue_placeholder_values={
            "DIALOGUE_EVENT_1": "<Subject 1> (S1) says, <d>[English] Test line.</d>"
        },
        packet=packet,
    )
    detailed_description = final_text.split("detailed_description:\n", 1)[1].split(
        "\n\noverall_soundscape:"
    )[0]
    assert detailed_description.count("[Shot 1]") == 1
    assert detailed_description.count("[Shot 2] At 00:02.850,") == 1
    assert detailed_description.index("[Shot 1]") < detailed_description.index("[Shot 2]")
    # Dialogue (shot 1) precedes the cut; reaction/ending (shot 2) follow it.
    assert detailed_description.index("[Shot 1]") < detailed_description.index(
        "Alberto listens attentively."
    )
    assert detailed_description.index("Alberto listens attentively.") > detailed_description.index(
        "[Shot 2]"
    )

    from h3_studio.planning.prompt_composition_v3 import evaluate_v3_final_prompt_gates

    assert evaluate_v3_final_prompt_gates(final_text, expected_shot_count=plan.shot_count()) == ()
    # Confirms the single-shot gate call (its own default expected_shot_count=1)
    # correctly REJECTS this same two-shot prompt -- proving the gate is
    # actually shot-count-aware, not merely permissive.
    assert "SHOT_COUNT_MATCHES_RESOLVED_CAMERA_AUTHORITY" in evaluate_v3_final_prompt_gates(
        final_text
    )


def test_resolve_scene_transition_mode_same_environment_is_continuation() -> None:
    from h3_studio.planning.prompt_composition_v3 import resolve_scene_transition_mode
    from h3_studio.story.temporal import EnvironmentContinuityState

    previous = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    current = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    assert resolve_scene_transition_mode(current, previous) == "SAME_SCENE_CONTINUATION"


def test_resolve_scene_transition_mode_shot_cut_without_environment_change_is_new_shot() -> None:
    from h3_studio.planning.prompt_composition_v3 import resolve_scene_transition_mode
    from h3_studio.story.temporal import EnvironmentContinuityState

    previous = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    current = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    assert (
        resolve_scene_transition_mode(current, previous, shot_cut_requested=True)
        == "SAME_SCENE_NEW_SHOT"
    )


def test_resolve_scene_transition_mode_different_location_is_new_scene() -> None:
    from h3_studio.planning.prompt_composition_v3 import resolve_scene_transition_mode
    from h3_studio.story.temporal import EnvironmentContinuityState

    previous = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    current = EnvironmentContinuityState(location="Luca's bedroom", time_of_day="afternoon")
    assert resolve_scene_transition_mode(current, previous) == "NEW_SCENE_REESTABLISH"


def test_resolve_scene_transition_mode_opposite_time_of_day_is_new_scene() -> None:
    """A real scene change: incompatible previous physical/lighting state
    must not be pretended to continue merely because a previous Clip
    exists (plan directive Sec. 12)."""
    from h3_studio.planning.prompt_composition_v3 import resolve_scene_transition_mode
    from h3_studio.story.temporal import EnvironmentContinuityState

    previous = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="night")
    current = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    assert resolve_scene_transition_mode(current, previous) == "NEW_SCENE_REESTABLISH"


def test_resolve_scene_transition_mode_no_previous_clip_is_continuation_by_default() -> None:
    from h3_studio.planning.prompt_composition_v3 import resolve_scene_transition_mode
    from h3_studio.story.temporal import EnvironmentContinuityState

    current = EnvironmentContinuityState(location="Portorosso harbor", time_of_day="afternoon")
    assert resolve_scene_transition_mode(current, None) == "SAME_SCENE_CONTINUATION"


def test_real_projector_records_scene_transition_mode_new_scene() -> None:
    """The real ClipSpec projector wires resolve_scene_transition_mode
    through to the resulting TemporalPerformancePlan when the caller
    supplies real current/previous environment state -- this is real
    evidence, not a claim about full workflow-selection integration
    (that remains open, see the fork's report)."""
    from h3_studio.story.temporal import EnvironmentContinuityState

    spec = _two_speaker_spec()
    plan_default = project_temporal_performance_plan_from_clip_spec(
        spec, effective_new_footage_sec=5.17, character_key_by_speaker=_CHAR_KEYS
    )
    assert plan_default.scene_transition_mode == "SAME_SCENE_CONTINUATION"

    plan_new_scene = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        current_environment=EnvironmentContinuityState(location="A", time_of_day="night"),
        previous_ending_environment=EnvironmentContinuityState(location="B", time_of_day="night"),
    )
    assert plan_new_scene.scene_transition_mode == "NEW_SCENE_REESTABLISH"
    assert plan_new_scene.canonical_sha256() != plan_default.canonical_sha256()


@pytest.mark.asyncio
async def test_real_path_voice_reference_established_once_not_repeated_for_returning_speaker() -> None:
    """Plan directive Sec. 7-8: the voice-timbre relationship clause
    appears only on each Character's FIRST vocal event in the target; a
    returning speaker's later turn reuses the bare Subject/Sx reference."""
    bindings = (
        SpeakerBinding(
            speaker_key="p1",
            subject_index=1,
            character_label="Kira",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="p2",
            subject_index=2,
            character_label="Denny",
            picture_slot_indexes=(2,),
            audio_slot_index=2,
        ),
    )
    turns = (
        DialogueTurn(
            order=1, speaker_key="p1", language="English", text="We should turn back now.",
            listener_behavior="Denny frowns, considering.",
        ),
        DialogueTurn(
            order=2, speaker_key="p2", language="English", text="Not yet, I can still see the trail.",
            listener_behavior="Kira crosses her arms, unconvinced.",
        ),
        DialogueTurn(
            order=3, speaker_key="p1", language="English", text="Fine, ten more minutes.",
            listener_behavior="Denny nods and starts walking.",
        ),
    )
    spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira and Denny debate the route.",
        style="Stylized 3D animation.",
        continuity="Remain on the same forest trail.",
        camera="Static two-shot.",
        actions="Kira stops and turns to face Denny.",
        audio="Wind through the trees.",
        ending_state="Both continue walking down the trail.",
        bindings=bindings,
        dialogue_turns=turns,
    )
    char_keys = {"p1": "CHARACTER_A", "p2": "CHARACTER_B"}
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=12.0,
        character_key_by_speaker=char_keys,
        speaker_audio_tags={"p1": "<Audio 1>", "p2": "<Audio 2>"},
    )
    # Exactly two vocal-relationship establishments (one per distinct
    # speaker: p1's first turn and p2's first turn) -- p1's THIRD turn
    # (a return) must not repeat the clause a second time.
    assert result.text.count("speaking with the voice timbre referenced from") == 2
    assert result.text.count("<Subject 1> (S1) says,") == 1  # p1's returning turn


@pytest.mark.asyncio
async def test_v3_retention_analysis_has_no_internal_planning_label() -> None:
    """Plan directive Sec. 16: the continuity fact must not carry an
    internal-sounding label like 'Additional authored continuity:' into
    model-facing retention_analysis -- V1/V2's shared
    _continuity_retention_line stays completely unchanged; V3 uses its own
    local, non-internal phrasing for the identical underlying fact."""
    spec = _two_speaker_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert "Additional authored continuity" not in result.text
    assert "authored" not in result.text.lower()
    assert f"Environment: fully_preserved - {spec.continuity}" in result.text


@pytest.mark.asyncio
async def test_real_path_closure_event_not_duplicated_single_speaker_and_a_to_b() -> None:
    """Plan directive Sec. 12-13: with a properly-authored (forward-looking,
    non-closure-restating) ending_state, the speaker-closure fact is
    asserted exactly once per dialogue turn -- not once by the
    ACTIVE_SPEAKER_CLOSURE beat and again by a later beat's prose."""

    def _closure_mentions(text: str) -> int:
        return text.count("finishes the line and closes their mouth")

    single = _two_speaker_spec()
    result_single = await compose_v3_execution_prompt(
        single,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert _closure_mentions(result_single.text) == 1

    bindings = (
        SpeakerBinding(
            speaker_key="p1", subject_index=1, character_label="Kira",
            picture_slot_indexes=(1,), audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="p2", subject_index=2, character_label="Denny",
            picture_slot_indexes=(2,), audio_slot_index=2,
        ),
    )
    turns = (
        DialogueTurn(
            order=1, speaker_key="p1", language="English", text="We should turn back now.",
            listener_behavior="Denny frowns, considering.",
        ),
        DialogueTurn(
            order=2, speaker_key="p2", language="English", text="Not yet, I can still see the trail.",
            listener_behavior="Kira crosses her arms, unconvinced.",
        ),
    )
    ab_spec = ClipSpec(
        purpose="qualification fixture",
        story_intent="Kira and Denny debate the route.",
        style="Stylized 3D animation.",
        continuity="Remain on the same forest trail.",
        camera="Static two-shot.",
        actions="Kira stops and turns to face Denny.",
        audio="Wind through the trees.",
        ending_state="Both continue walking down the trail.",
        bindings=bindings,
        dialogue_turns=turns,
    )
    result_ab = await compose_v3_execution_prompt(
        ab_spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=8.0,
        character_key_by_speaker={"p1": "CHARACTER_A", "p2": "CHARACTER_B"},
        speaker_audio_tags={"p1": "<Audio 1>", "p2": "<Audio 2>"},
    )
    assert _closure_mentions(result_ab.text) == 2


# --------------------------------------------------------------------------
# REAL-PATH: project_temporal_performance_plan_for_silent_clip_spec /
# compose_v3_execution_prompt -- true NO_DIALOGUE as a first-class V3 shape
# (plan directive "V3 PRODUCTION ENGINE COMPLETENESS CLOSURE" Sec. 2-4).
# --------------------------------------------------------------------------


def _silent_clip_spec(*, music_intent: str | None = None) -> ClipSpec:
    bindings = (
        SpeakerBinding(
            speaker_key="zara",
            subject_index=1,
            character_label="Zara",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
    )
    return ClipSpec(
        purpose="qualification fixture",
        story_intent="Zara walks alone along the harbor.",
        style="Stylized 3D animation, late golden-hour light.",
        continuity="Zara's footsteps echo softly as she walks along the stone quay.",
        camera="A slow tracking shot following Zara from behind.",
        actions="Zara walks toward the harbor's edge, hands in her pockets.",
        audio="Harbor water and light wind.",
        music_intent=music_intent,
        ending_state="Zara stops at the railing and looks out over the water.",
        bindings=bindings,
        dialogue_turns=(),
    )


def test_silent_projector_produces_zero_vocal_covered_plan() -> None:
    spec = _silent_clip_spec()
    plan = project_temporal_performance_plan_for_silent_clip_spec(
        spec, effective_new_footage_sec=5.17, character_keys=("CHARACTER_A",)
    )
    assert [b.kind for b in plan.beats] == ["OPENING_STATE", "PHYSICAL_ACTION", "ENDING_STATE"]
    assert all(b.kind != "DIALOGUE_EVENT" for b in plan.beats)
    coverage = evaluate_temporal_event_coverage(plan)
    assert coverage.covered is True, coverage.uncovered_intervals


def test_silent_projector_rejects_spec_with_dialogue_turns() -> None:
    spec = _two_speaker_spec()
    with pytest.raises(ValueError, match="requires zero dialogue_turns"):
        project_temporal_performance_plan_for_silent_clip_spec(
            spec, effective_new_footage_sec=5.17, character_keys=("CHARACTER_A",)
        )


@pytest.mark.asyncio
async def test_compose_v3_execution_prompt_true_no_dialogue_end_to_end() -> None:
    """Directive Sec. 2/4 case A: 0 DialogueEvents, 0 dialogue placeholders,
    0 final <d> blocks, 0 Sx, 0 Character voice Audio references, natural
    six-section grammar, real projected ActionBeat/ending-state content --
    never Composer-fabricated filler."""
    spec = _silent_clip_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker={"zara": "CHARACTER_A"},
    )
    assert result.frozen.frozen_packet.dialogue_events == ()
    assert result.frozen.frozen_packet.has_audio_reference is False
    assert "<d>" not in result.text and "</d>" not in result.text
    assert "(S1)" not in result.text
    assert "<Audio" not in result.text
    assert "[[" not in result.text and "]]" not in result.text
    assert "harbor" in result.text.lower()
    assert "non_diegetic_music:\nN/A" in result.text


@pytest.mark.asyncio
async def test_compose_v3_execution_prompt_no_dialogue_with_music() -> None:
    spec = _silent_clip_spec(music_intent="Gentle instrumental strings, slow tempo.")
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker={"zara": "CHARACTER_A"},
    )
    assert "<d>" not in result.text
    assert "non_diegetic_music:\nGentle instrumental strings, slow tempo." in result.text


@pytest.mark.asyncio
async def test_compose_v3_execution_prompt_no_dialogue_rejects_accidental_voice_reference() -> None:
    """Directive Sec. 4 case D: a NO_DIALOGUE ClipSpec accidentally carrying
    a Character voice Audio reference must FAIL before the Composer/H3 are
    ever reached -- proven here at the projector-dispatch boundary (the
    real request path already prevents this via the existing zero-unused-
    voice-reference resolver, so this exercises the defense-in-depth
    structural guard directly)."""
    spec = _silent_clip_spec()
    with pytest.raises(ValueError, match="V3_SILENT_CLIP_UNEXPECTED_VOICE_REFERENCE"):
        await compose_v3_execution_prompt(
            spec,
            composer=FakePromptComposer(),
            composer_policy_text="TIMELINE_FIRST_POLICY_V1",
            effective_new_footage_sec=5.17,
            character_key_by_speaker={"zara": "CHARACTER_A"},
            speaker_audio_tags={"zara": "<Audio 1>"},
        )


@pytest.mark.asyncio
async def test_no_dialogue_composer_never_receives_dialogue_placeholder() -> None:
    """Confirms the Composer's packet input contains zero dialogue_events
    for a true NO_DIALOGUE Clip -- there is no placeholder for it to
    receive, by construction."""
    seen_packets: list[PromptCompositionPacket] = []

    class _SpyComposer:
        async def compose(self, packet: PromptCompositionPacket, *, repair_errors: tuple[str, ...] = ()):
            seen_packets.append(packet)
            return default_fake_draft(packet)

    spec = _silent_clip_spec()
    await compose_v3_execution_prompt(
        spec,
        composer=_SpyComposer(),  # type: ignore[arg-type]
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker={"zara": "CHARACTER_A"},
    )
    assert len(seen_packets) == 1
    assert seen_packets[0].dialogue_events == ()


@pytest.mark.asyncio
async def test_adapt_v3_result_mode_is_silent_for_no_dialogue() -> None:
    spec = _silent_clip_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker={"zara": "CHARACTER_A"},
    )
    adapted = adapt_v3_result_to_h3_execution_prompt_result(spec, result)
    assert adapted.mode == "SILENT"
    assert adapted.active_speakers == ()
    assert adapted.active_audio_slots == ()


@pytest.mark.asyncio
async def test_adapt_v3_result_mode_is_speech_for_dialogue() -> None:
    spec = _two_speaker_spec()
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.17,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    adapted = adapt_v3_result_to_h3_execution_prompt_result(spec, result)
    assert adapted.mode == "SPEECH"


# ---------------------------------------------------------------------------
# Long-dialogue automatic multi-Clip segmentation
# ("V3 PRODUCTION ENGINE COMPLETENESS CLOSURE" Sec. 5-9)
# ---------------------------------------------------------------------------


def _long_monologue_spec() -> ClipSpec:
    """Real historical Q4-style multi-sentence monologue fixture -- three
    complete sentences, deliberately too long for one target's speech
    budget, with only tier-1 (.!?) sentence-final boundaries so segmentation
    never falls back to an unsafe bare-comma freeze point."""
    bindings = (
        SpeakerBinding(
            speaker_key="zara",
            subject_index=1,
            character_label="Zara",
            picture_slot_indexes=(1,),
            audio_slot_index=1,
        ),
        SpeakerBinding(
            speaker_key="mo",
            subject_index=2,
            character_label="Mo",
            picture_slot_indexes=(2,),
            audio_slot_index=2,
        ),
    )
    turns = (
        DialogueTurn(
            order=1,
            speaker_key="zara",
            language="English",
            text=(
                "I first walked along the harbor wall at dawn. "
                "Mo pointed out toward the water and I finally saw it myself. "
                "It was larger than anything I had imagined."
            ),
        ),
    )
    return ClipSpec(
        purpose="long-dialogue segmentation fixture",
        story_intent="Zara recounts a harbor memory to Mo across multiple targets.",
        style="Stylized 3D animation, late golden-hour light.",
        continuity="Remain in the same harbor geography with the same clothing, props, and environment.",
        camera="A restrained medium two-shot holding both subjects readable.",
        actions="Zara gestures toward the harbor.",
        audio="Harbor water and light wind.",
        ending_state="Zara and Mo settle into the ending composition.",
        bindings=bindings,
        dialogue_turns=turns,
    )

def test_plan_long_dialogue_v3_segments_preserves_exact_lexical_sequence() -> None:
    """Hard invariant: SOURCE_DIALOGUE_LEXICAL_SEQUENCE ==
    CONCATENATED_SPEECH_BEAT_LEXICAL_SEQUENCE. No word may be cut,
    duplicated, reordered, or paraphrased by segmentation. Each segment's
    real per-segment ClipSpec (the exact object that will be finalized
    into the actual <d> block) is checked directly, not the non-lexical
    TemporalBeat description."""
    import re as _re

    spec = _long_monologue_spec()
    segments = plan_long_dialogue_v3_segments(
        spec,
        segment_effective_footage_sec=(6.5, 6.5, 6.5),
        character_key_by_speaker=_CHAR_KEYS,
    )
    assert len(segments) == 3

    source_words = tuple(_re.findall(r"[\w'-]+", spec.dialogue_turns[0].text.casefold()))
    reconstructed: list[str] = []
    for segment in segments:
        turns = segment.clip_spec.dialogue_turns
        assert len(turns) == 1, "each segment must carry exactly one DialogueTurn"
        reconstructed.extend(_re.findall(r"[\w'-]+", turns[0].text.casefold()))
    assert tuple(reconstructed) == source_words


def test_plan_long_dialogue_v3_segments_each_target_has_complete_temporal_plan() -> None:
    """Every segment gets a real, individually-covered TemporalPerformancePlan
    (opening/dialogue/closure/reaction-or-settle/ending) -- not a bare text
    split."""
    spec = _long_monologue_spec()
    segments = plan_long_dialogue_v3_segments(
        spec,
        segment_effective_footage_sec=(6.5, 6.5, 6.5),
        character_key_by_speaker=_CHAR_KEYS,
    )
    for segment in segments:
        kinds = [b.kind for b in segment.temporal_plan.beats]
        assert "DIALOGUE_EVENT" in kinds
        assert "ACTIVE_SPEAKER_CLOSURE" in kinds
        assert "ENDING_STATE" in kinds
        assert evaluate_temporal_event_coverage(segment.temporal_plan).covered is True


def test_plan_long_dialogue_v3_segments_no_future_segment_leakage() -> None:
    """Each segment's own real DialogueTurn text must never contain another
    segment's dialogue words, and the exact expected per-sentence split is
    verified explicitly."""
    spec = _long_monologue_spec()
    segments = plan_long_dialogue_v3_segments(
        spec,
        segment_effective_footage_sec=(6.5, 6.5, 6.5),
        character_key_by_speaker=_CHAR_KEYS,
    )
    segment_texts = [segment.clip_spec.dialogue_turns[0].text for segment in segments]

    assert segment_texts[0] == "I first walked along the harbor wall at dawn."
    assert segment_texts[1] == "Mo pointed out toward the water and I finally saw it myself."
    assert segment_texts[2] == "It was larger than anything I had imagined."
    for i, text_i in enumerate(segment_texts):
        for j, text_j in enumerate(segment_texts):
            if i != j:
                assert text_j not in text_i, (
                    f"segment {i} DialogueTurn text leaked segment {j}'s dialogue text"
                )


def test_plan_long_dialogue_v3_segments_only_final_segment_uses_real_ending_state() -> None:
    """Non-final segments must never claim the real authored ending state
    (that belongs only to the last segment) and must use purely physical,
    non-speech-implying closure text -- never a leaked
    "continues talking"-style phrase (the historical Q4 defect class)."""
    spec = _long_monologue_spec()
    segments = plan_long_dialogue_v3_segments(
        spec,
        segment_effective_footage_sec=(6.5, 6.5, 6.5),
        character_key_by_speaker=_CHAR_KEYS,
    )
    for segment in segments[:-1]:
        assert segment.clip_spec.ending_state != spec.ending_state
        lowered = segment.clip_spec.ending_state.lower()
        for banned in ("continue", "resume", "more to", "goes on"):
            assert banned not in lowered
        assert "[[CHARACTER_A]]" in segment.clip_spec.ending_state

    assert segments[-1].clip_spec.ending_state == spec.ending_state


def test_plan_long_dialogue_v3_segments_consistent_speaker_identity_across_segments() -> None:
    """Same Character/target-local speaker identity throughout every
    segment -- segmentation must never alter speaker resolution."""
    spec = _long_monologue_spec()
    segments = plan_long_dialogue_v3_segments(
        spec,
        segment_effective_footage_sec=(6.5, 6.5, 6.5),
        character_key_by_speaker=_CHAR_KEYS,
    )
    for segment in segments:
        dialogue_beat = next(
            b for b in segment.temporal_plan.beats if b.kind == "DIALOGUE_EVENT"
        )
        assert dialogue_beat.active_speaker_key == "CHARACTER_A"
        assert segment.clip_spec.dialogue_turns[0].speaker_key == "zara"


@pytest.mark.asyncio
async def test_plan_long_dialogue_v3_segments_compiles_to_valid_v3_prompts() -> None:
    """Each segment must actually compile through the REAL end-to-end
    compose_v3_execution_prompt pipeline (fake composer for this offline
    test) to a valid, gate-clean V3 prompt containing only that segment's
    own dialogue exactly once -- proving the segmentation integrates
    correctly with the same pipeline an ordinary single-target Clip uses,
    not a parallel/simplified path."""
    spec = _long_monologue_spec()
    segments = plan_long_dialogue_v3_segments(
        spec,
        segment_effective_footage_sec=(6.5, 6.5, 6.5),
        character_key_by_speaker=_CHAR_KEYS,
    )
    expected_segment_texts = [
        "I first walked along the harbor wall at dawn.",
        "Mo pointed out toward the water and I finally saw it myself.",
        "It was larger than anything I had imagined.",
    ]
    for segment, expected_text in zip(segments, expected_segment_texts, strict=True):
        result = await compose_v3_execution_prompt(
            segment.clip_spec,
            composer=FakePromptComposer(),
            composer_policy_text="TIMELINE_FIRST_POLICY_V1",
            effective_new_footage_sec=segment.effective_new_footage_sec,
            character_key_by_speaker=_CHAR_KEYS,
            speaker_audio_tags={"zara": "<Audio 1>"},
        )
        assert result.text.count(f"[English] {expected_text}</d>") == 1
        for other_text in expected_segment_texts:
            if other_text != expected_text:
                assert other_text not in result.text


def test_plan_long_dialogue_v3_segments_requires_single_turn() -> None:
    spec = _two_speaker_spec()
    two_turn_spec = spec.model_copy(
        update={
            "dialogue_turns": (
                spec.dialogue_turns[0],
                DialogueTurn(order=2, speaker_key="mo", language="English", text="Understood."),
            )
        }
    )
    with pytest.raises(ValueError, match="exactly one DialogueTurn"):
        plan_long_dialogue_v3_segments(
            two_turn_spec,
            segment_effective_footage_sec=(2.5, 2.5),
            character_key_by_speaker=_CHAR_KEYS,
        )


def test_plan_long_dialogue_v3_segments_requires_at_least_two_footage_budgets() -> None:
    spec = _long_monologue_spec()
    with pytest.raises(ValueError, match="at least 2 target footage"):
        plan_long_dialogue_v3_segments(
            spec,
            segment_effective_footage_sec=(5.0,),
            character_key_by_speaker=_CHAR_KEYS,
        )


def test_plan_long_dialogue_v3_segments_raises_replan_when_still_unsafe() -> None:
    """Even with segmentation available, a beat that still cannot fit its
    per-target budget must fail safely, never freeze an over-budget or
    lexically-altered beat."""
    from h3_studio.production.speech_contract import LongDialogueReplanRequired

    spec = _long_monologue_spec()
    with pytest.raises(LongDialogueReplanRequired):
        plan_long_dialogue_v3_segments(
            spec,
            # Far too little footage per segment for the real authored text.
            segment_effective_footage_sec=(0.3, 0.3, 0.3),
            character_key_by_speaker=_CHAR_KEYS,
        )


@pytest.mark.asyncio
async def test_plan_dialogue_arc_v3_segments_reuses_durable_multispeaker_packing() -> None:
    """V3 must not create a second multi-speaker splitter or ask a later
    target to regenerate dialogue.  The durable Arc decides two packed
    targets; each exact subset becomes its own covered V3 timeline."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="We should leave before sunset."),
                DialogueTurn(order=2, speaker_key="mo", language="English", text="Then take the lower path."),
                DialogueTurn(order=3, speaker_key="zara", language="English", text="It keeps us near the water."),
                DialogueTurn(order=4, speaker_key="mo", language="English", text="I will carry the lantern."),
            )
        }
    )
    arc = build_dialogue_arc_plan(
        continuation_id="v3-packed-arc",
        participants=("zara", "mo"),
        turns=tuple(
            DialogueArcTurn(
                order=turn.order,
                speaker_key=turn.speaker_key,
                text=turn.text,
                speech_rate=SpeechRate.NATURAL,
            )
            for turn in spec.dialogue_turns
        ),
        effective_new_footage_sec=6.0,
    )
    assert arc.segment_count == 2

    segments = plan_dialogue_arc_v3_segments(
        spec,
        arc_plan=arc,
        segment_effective_footage_sec=(6.0, 6.0),
        character_key_by_speaker=_CHAR_KEYS,
    )
    assert [segment.segment_index for segment in segments] == [1, 2]
    assert [
        [turn.speaker_key for turn in segment.clip_spec.dialogue_turns] for segment in segments
    ] == [["zara", "mo"], ["zara", "mo"]]
    assert [
        [turn.text for turn in segment.clip_spec.dialogue_turns] for segment in segments
    ] == [
        ["We should leave before sunset.", "Then take the lower path."],
        ["It keeps us near the water.", "I will carry the lantern."],
    ]
    assert all(
        turn.speech_rate is SpeechRate.NATURAL
        for segment in segments
        for turn in segment.clip_spec.dialogue_turns
    )
    for segment in segments:
        assert evaluate_temporal_event_coverage(segment.temporal_plan).covered is True
        assert [beat.active_speaker_key for beat in segment.temporal_plan.beats if beat.kind == "DIALOGUE_EVENT"] == (
            ["CHARACTER_A", "CHARACTER_B"]
        )

    # The second target owns only its own exact turns; future text never
    # appears in the earlier composition input or final prompt.
    first = await compose_v3_execution_prompt(
        segments[0].clip_spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=segments[0].effective_new_footage_sec,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>", "mo": "<Audio 2>"},
    )
    assert "We should leave before sunset." in first.text
    assert "Then take the lower path." in first.text
    assert "It keeps us near the water." not in first.text
    assert "I will carry the lantern." not in first.text


def test_plan_dialogue_arc_v3_segments_requires_budget_for_every_durable_target() -> None:
    spec = _two_speaker_spec()
    arc = build_dialogue_arc_plan(
        continuation_id="v3-packed-arc-budgets",
        participants=("zara", "mo"),
        turns=(
            DialogueArcTurn(order=1, speaker_key="zara", text="We should leave before sunset."),
            DialogueArcTurn(order=2, speaker_key="mo", text="Then take the lower path."),
            DialogueArcTurn(order=3, speaker_key="zara", text="It keeps us near the water."),
            DialogueArcTurn(order=4, speaker_key="mo", text="I will carry the lantern."),
        ),
        effective_new_footage_sec=6.0,
    )
    with pytest.raises(ValueError, match="one effective footage budget"):
        plan_dialogue_arc_v3_segments(
            spec,
            arc_plan=arc,
            segment_effective_footage_sec=(6.0,),
            character_key_by_speaker=_CHAR_KEYS,
        )


@pytest.mark.asyncio
async def test_v3_finalizer_keeps_pure_speech_rate_separate_from_performance() -> None:
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(
                    order=1,
                    speaker_key="zara",
                    language="English",
                    text="We need to leave now.",
                    speech_rate=SpeechRate.FAST,
                    performance_intent="quietly terrified but controlled",
                ),
            )
        }
    )
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="TIMELINE_FIRST_POLICY_V1",
        effective_new_footage_sec=5.0,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert "speaking quickly" in result.text
    event = result.frozen.frozen_packet.dialogue_events[0]
    assert event.delivery_intent == "speaking quickly"
    assert event.semantic_role == "quietly terrified but controlled"


def test_spatial_beats_are_ordered_and_owned_by_character_not_screen_side() -> None:
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="I will go first."),
                DialogueTurn(order=2, speaker_key="mo", language="English", text="I will follow."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="a_crosses", character_key="CHARACTER_A", timeline_order=150,
                    blocking=SpatialBlockingIntent(
                        subject_index=1, horizontal_zone="RIGHT",
                        motion_action="[[CHARACTER_A]] crosses to screen-right.",
                    ),
                ),
                SpatialBeatIntent(
                    beat_id="b_settles", character_key="CHARACTER_B", timeline_order=250,
                    blocking=SpatialBlockingIntent(
                        subject_index=2, horizontal_zone="LEFT",
                        motion_action="[[CHARACTER_B]] settles at screen-left.",
                    ),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_from_clip_spec(
        spec, effective_new_footage_sec=5.0, character_key_by_speaker=_CHAR_KEYS
    )
    spatial = [beat for beat in plan.beats if beat.authority_source_type == "SpatialBeatIntent"]
    assert [beat.beat_id for beat in spatial] == ["a_crosses", "b_settles"]
    assert [beat.spatial_owner_keys for beat in spatial] == [("CHARACTER_A",), ("CHARACTER_B",)]
    packet = project_composition_packet_from_temporal_plan(
        plan, task_role="START", has_audio_reference=True, style=spec.style,
        location_environment=spec.continuity, continuity_intent=spec.continuity,
        camera_intent=spec.camera, character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec.audio, music_intent="N/A", ending_state_intent=spec.ending_state,
    )
    actions = {beat.beat_id: beat for beat in packet.action_beats}
    assert actions["a_crosses"].spatial_owner_keys == ("CHARACTER_A",)
    assert actions["a_crosses"].spatial_blocking[0].horizontal_zone == "RIGHT"


def test_scene_transition_mode_is_runtime_validated() -> None:
    with pytest.raises(ValueError):
        SceneTransitionMode("SOMETHING_INVALID")


def test_spatial_dialogue_interleaving_uses_one_global_order() -> None:
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="I will go first."),
                DialogueTurn(order=2, speaker_key="mo", language="English", text="I will follow."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="cross_after_a", character_key="CHARACTER_A", timeline_order=150,
                    blocking=SpatialBlockingIntent(subject_index=1, horizontal_zone="RIGHT", motion_action="A crosses."),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_from_clip_spec(
        spec, effective_new_footage_sec=5.0, character_key_by_speaker=_CHAR_KEYS
    )
    ids = [beat.beat_id for beat in plan.beats]
    assert ids.index("dialogue_1") < ids.index("cross_after_a") < ids.index("dialogue_2")
    packet = project_composition_packet_from_temporal_plan(
        plan, task_role="START", has_audio_reference=True, style=spec.style,
        location_environment=spec.continuity, continuity_intent=spec.continuity,
        camera_intent=spec.camera, character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec.audio, music_intent="N/A", ending_state_intent=spec.ending_state,
    )
    sequence = packet.authoritative_beat_id_sequence()
    assert sequence.index("dialogue_1") < sequence.index("cross_after_a") < sequence.index("dialogue_2")


def test_spatial_global_order_rejects_reserved_dialogue_slot() -> None:
    spec = _two_speaker_spec().model_copy(update={"spatial_beats": (
        SpatialBeatIntent(beat_id="bad_slot", character_key="CHARACTER_A", timeline_order=100,
            blocking=SpatialBlockingIntent(subject_index=1, motion_action="moves.")),
    )})
    with pytest.raises(ValueError, match="GLOBAL_TEMPORAL_ORDER_RESERVED_COLLISION"):
        project_temporal_performance_plan_from_clip_spec(
            spec, effective_new_footage_sec=5.0, character_key_by_speaker=_CHAR_KEYS
        )


# --------------------------------------------------------------------------
# Stage 1: Dialogue -> Closure Structural Linkage, Adjacency, and Non-Bypassable
# Backend-Owned Global Temporal Validation
# --------------------------------------------------------------------------


def _make_test_beat(
    beat_id: str,
    order: int,
    kind: str,
    *,
    dialogue_turn_order: int | None = None,
    closure_for_turn_order: int | None = None,
    authority_source_type: str = "TestAuthority",
    authority_source_key: str = "test_key",
    description: str = "test description",
    feasibility_window_sec: tuple[float, float] | None = None,
) -> TemporalBeat:
    return TemporalBeat(
        beat_id=beat_id,
        order=order,
        kind=kind,  # type: ignore[arg-type]
        dialogue_turn_order=dialogue_turn_order,
        closure_for_turn_order=closure_for_turn_order,
        authority_source_type=authority_source_type,
        authority_source_key=authority_source_key,
        description=description,
        feasibility_window_sec=feasibility_window_sec,
    )


def test_temporal_plan_construction_rejects_caller_bypass_flag() -> None:
    """1 & 16: enforce_dialogue_closure_adjacency cannot be set by caller to bypass safety."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE", feasibility_window_sec=(0.0, 1.0)),
        _make_test_beat("ending", 200, "ENDING_STATE", feasibility_window_sec=(1.0, 5.0)),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    assert plan.target_duration_sec == 5.0

    with pytest.raises(ValidationError, match="extra_forbidden"):
        TemporalPerformancePlan(
            target_duration_sec=5.0,
            beats=beats,
            enforce_dialogue_closure_adjacency=False,  # type: ignore[call-arg]
        )


def test_validate_v3_production_temporal_plan_valid_dialogue_closure_passes() -> None:
    """2 & 15: valid Dialogue -> Closure timeline passes and produces deterministic order."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE", feasibility_window_sec=(0.0, 1.0)),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1, feasibility_window_sec=(1.0, 2.0)),
        _make_test_beat("closure_1", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1, feasibility_window_sec=(2.0, 2.15)),
        _make_test_beat("reaction_1", 120, "LISTENER_REACTION", feasibility_window_sec=(2.15, 3.0)),
        _make_test_beat("ending", 200, "ENDING_STATE", feasibility_window_sec=(3.0, 5.0)),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    validate_v3_production_temporal_plan(plan)
    assert plan.canonical_sha256() == plan.canonical_sha256()


def test_validate_v3_production_temporal_plan_dialogue_without_closure_fails() -> None:
    """3: Dialogue without matching Closure fails with DIALOGUE_CLOSURE_MISSING."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE", feasibility_window_sec=(0.0, 1.0)),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1, feasibility_window_sec=(1.0, 2.0)),
        _make_test_beat("reaction_1", 120, "LISTENER_REACTION", feasibility_window_sec=(2.0, 3.0)),
        _make_test_beat("ending", 200, "ENDING_STATE", feasibility_window_sec=(3.0, 5.0)),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_MISSING"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_duplicate_closures_fails() -> None:
    """4: Duplicate Closures for the same dialogue turn fail with DUPLICATE_SPEAKER_CLOSURE."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("closure_1a", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("closure_1b", 111, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DUPLICATE_SPEAKER_CLOSURE"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_orphan_closure_fails() -> None:
    """5: Orphan Closure without dialogue fails with ORPHAN_SPEAKER_CLOSURE."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("closure_1", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="ORPHAN_SPEAKER_CLOSURE"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_closure_before_dialogue_fails() -> None:
    """6: Closure appearing before its Dialogue fails with CLOSURE_BEFORE_DIALOGUE."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("closure_1", 90, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="CLOSURE_BEFORE_DIALOGUE"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_wrong_linkage_fails() -> None:
    """7: Structural mismatch (Closure linked to wrong dialogue turn) fails with DIALOGUE_CLOSURE_STRUCTURAL_MISMATCH."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("closure_2", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=2),
        _make_test_beat("dialogue_2", 150, "DIALOGUE_EVENT", dialogue_turn_order=2),
        _make_test_beat("closure_1", 160, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_STRUCTURAL_MISMATCH"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_spatial_between_dialogue_closure_fails() -> None:
    """8: Spatial beat intervening between Dialogue and Closure fails with DIALOGUE_CLOSURE_ADJACENCY_VIOLATION."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("spatial_cross", 105, "PHYSICAL_ACTION"),
        _make_test_beat("closure_1", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_ADJACENCY_VIOLATION"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_camera_between_dialogue_closure_fails() -> None:
    """9: Camera event intervening between Dialogue and Closure fails with DIALOGUE_CLOSURE_ADJACENCY_VIOLATION."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("camera_move", 105, "CAMERA_PROGRESS"),
        _make_test_beat("closure_1", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_ADJACENCY_VIOLATION"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_reaction_between_dialogue_closure_fails() -> None:
    """10: Reaction intervening between Dialogue and Closure fails with DIALOGUE_CLOSURE_ADJACENCY_VIOLATION."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("reaction_1", 105, "LISTENER_REACTION"),
        _make_test_beat("closure_1", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_ADJACENCY_VIOLATION"):
        validate_v3_production_temporal_plan(plan)


def test_validate_v3_production_temporal_plan_next_dialogue_before_closure_fails() -> None:
    """11: Next Dialogue starting before previous speaker Closure fails with DIALOGUE_CLOSURE_ADJACENCY_VIOLATION."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("dialogue_1", 100, "DIALOGUE_EVENT", dialogue_turn_order=1),
        _make_test_beat("dialogue_2", 105, "DIALOGUE_EVENT", dialogue_turn_order=2),
        _make_test_beat("closure_1", 110, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=1),
        _make_test_beat("closure_2", 115, "ACTIVE_SPEAKER_CLOSURE", closure_for_turn_order=2),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    plan = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_ADJACENCY_VIOLATION"):
        validate_v3_production_temporal_plan(plan)


def test_temporal_plan_duplicate_order_fails() -> None:
    """12: Duplicate global temporal order in plan is rejected by model validator."""
    beats = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("action_a", 100, "PHYSICAL_ACTION"),
        _make_test_beat("action_b", 100, "PHYSICAL_ACTION"),
        _make_test_beat("ending", 200, "ENDING_STATE"),
    )
    with pytest.raises(ValidationError, match="unique, ascending order"):
        TemporalPerformancePlan(target_duration_sec=5.0, beats=beats)


def test_global_temporal_order_reserved_collision_fails() -> None:
    """13: GlobalTemporalOrder.validate_spatial rejects collision with reserved dialogue/closure/reaction slots."""
    dialogue_orders = (1, 2)
    # Turn 1: 100 (dialogue), 110 (closure), 120 (reaction)
    with pytest.raises(ValueError, match="GLOBAL_TEMPORAL_ORDER_RESERVED_COLLISION"):
        GlobalTemporalOrder.validate_spatial(100, dialogue_orders)
    with pytest.raises(ValueError, match="GLOBAL_TEMPORAL_ORDER_RESERVED_COLLISION"):
        GlobalTemporalOrder.validate_spatial(110, dialogue_orders)
    with pytest.raises(ValueError, match="GLOBAL_TEMPORAL_ORDER_RESERVED_COLLISION"):
        GlobalTemporalOrder.validate_spatial(120, dialogue_orders)
    # Turn 2: 200, 210, 220
    with pytest.raises(ValueError, match="GLOBAL_TEMPORAL_ORDER_RESERVED_COLLISION"):
        GlobalTemporalOrder.validate_spatial(210, dialogue_orders)
    # Valid non-reserved slot passes
    GlobalTemporalOrder.validate_spatial(150, dialogue_orders)


def test_validate_v3_production_temporal_plan_ending_state_not_final_fails() -> None:
    """14: ENDING_STATE not at end or duplicated in middle fails with TEMPORAL_ENDING_STATE_NOT_FINAL."""
    # Last beat is not ENDING_STATE
    beats_no_end = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("action", 50, "PHYSICAL_ACTION"),
    )
    plan_no_end = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats_no_end)
    with pytest.raises(ValueError, match="TEMPORAL_ENDING_STATE_NOT_FINAL"):
        validate_v3_production_temporal_plan(plan_no_end)

    # ENDING_STATE in middle
    beats_mid_end = (
        _make_test_beat("opening", 10, "OPENING_STATE"),
        _make_test_beat("ending_early", 50, "ENDING_STATE"),
        _make_test_beat("ending_late", 200, "ENDING_STATE"),
    )
    plan_mid_end = TemporalPerformancePlan(target_duration_sec=5.0, beats=beats_mid_end)
    with pytest.raises(ValueError, match="TEMPORAL_ENDING_STATE_NOT_FINAL"):
        validate_v3_production_temporal_plan(plan_mid_end)


def test_prompt_origin_verification_rejects_plan_invalidation() -> None:
    """18: T2-H0A origin gate fails if temporal plan canonical hash changes."""
    spec = _two_speaker_spec()
    plan_a = project_temporal_performance_plan_from_clip_spec(
        spec, effective_new_footage_sec=5.17, character_key_by_speaker=_CHAR_KEYS
    )
    packet_a = project_composition_packet_from_temporal_plan(
        plan_a, task_role="START", has_audio_reference=True, style=spec.style,
        location_environment=spec.continuity, continuity_intent=spec.continuity,
        camera_intent=spec.camera, character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec.audio, music_intent="N/A", ending_state_intent=spec.ending_state,
    )
    draft_a = default_fake_draft(packet_a)
    kwargs = _finalize_kwargs(packet_a, draft_a)
    final_prompt = finalize_prompt_draft(
        draft_a,
        packet=packet_a,
        **kwargs,
    )

    # Simulated change in temporal authority
    packet_changed = packet_a.model_copy(update={"temporal_plan_sha256": "0" * 64})
    result = verify_v3_prompt_origin(
        frozen_draft=draft_a,
        frozen_packet=packet_a,
        current_authority_packet=packet_changed,
        candidate_final_prompt=final_prompt,
        **kwargs,
    )
    assert result.server_compiler_origin == "FAIL"
    assert result.temporal_plan_change_detected is True


# --------------------------------------------------------------------------
# Stage 2: Complete Visual Reference Authority + Spatial Character Binding
# --------------------------------------------------------------------------


def test_stage2_a_active_speaker_and_silent_listener_spatial_binding() -> None:
    """A: Active speaker + silent listener with SpatialBeat -> listener visual Subject resolves."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="I will step ahead."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="mo_repositions",
                    character_key="mo",
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(
                        subject_index=2,
                        horizontal_zone="CENTER",
                        motion_action="Mo remains quiet and steps into the center frame.",
                    ),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.0,
        character_key_by_speaker={"zara": "CHARACTER_A"},
    )
    spatial_beats = [b for b in plan.beats if b.authority_source_type == "SpatialBeatIntent"]
    assert len(spatial_beats) == 1
    assert spatial_beats[0].spatial_blocking[0].subject_index == 2
    assert spatial_beats[0].spatial_owner_keys == ("mo",)

    # Verify zero fake dialogue turns or vocal events for Mo
    dialogue_beats = [b for b in plan.beats if b.kind == "DIALOGUE_EVENT"]
    assert len(dialogue_beats) == 1
    assert dialogue_beats[0].involved_character_keys == ("CHARACTER_A",)


def test_stage2_b_silent_actor_without_speaker_binding_spatial_projection() -> None:
    """B: Silent actor without SpeakerBinding -> spatial projection succeeds via visual_reference_authority."""
    # Spec only has Zara bound in bindings (no SpeakerBinding for silent bystander)
    spec = _two_speaker_spec().model_copy(
        update={
            "bindings": (
                SpeakerBinding(speaker_key="zara", subject_index=1, character_label="Zara", audio_slot_index=1),
            ),
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="Watch the horizon."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="actor_b_enters",
                    character_key="silent_bystander",
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(
                        subject_index=2,
                        horizontal_zone="RIGHT",
                        motion_action="Bystander stands silently at screen-right.",
                    ),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.0,
        character_key_by_speaker={"zara": "CHARACTER_A"},
        visual_reference_authority={"silent_bystander": 2},
    )
    spatial_beats = [b for b in plan.beats if b.authority_source_type == "SpatialBeatIntent"]
    assert len(spatial_beats) == 1
    assert spatial_beats[0].spatial_blocking[0].subject_index == 2
    assert spatial_beats[0].spatial_owner_keys == ("silent_bystander",)


def test_stage2_c_no_dialogue_two_visible_spatial_characters() -> None:
    """C: NO_DIALOGUE + two visible spatial Characters -> both resolve; zero fake dialogue/audio."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (),
            "intentional_vocal_events": (),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="zara_moves",
                    character_key="zara",
                    timeline_order=10,
                    blocking=SpatialBlockingIntent(
                        subject_index=1,
                        horizontal_zone="LEFT",
                        motion_action="Zara moves to the left dock.",
                    ),
                ),
                SpatialBeatIntent(
                    beat_id="mo_watches",
                    character_key="mo",
                    timeline_order=20,
                    blocking=SpatialBlockingIntent(
                        subject_index=2,
                        horizontal_zone="RIGHT",
                        motion_action="Mo watches from the right pier.",
                    ),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_for_silent_clip_spec(
        spec,
        effective_new_footage_sec=5.0,
    )
    # Validate structure: OPENING -> 2 spatial beats -> ENDING
    assert plan.beats[0].kind == "OPENING_STATE"
    assert plan.beats[1].kind == "PHYSICAL_ACTION"
    assert plan.beats[1].beat_id == "zara_moves"
    assert plan.beats[1].spatial_blocking[0].subject_index == 1
    assert plan.beats[2].kind == "PHYSICAL_ACTION"
    assert plan.beats[2].beat_id == "mo_watches"
    assert plan.beats[2].spatial_blocking[0].subject_index == 2
    assert plan.beats[3].kind == "ENDING_STATE"

    # Zero dialogue, zero closure
    assert not any(b.kind in ("DIALOGUE_EVENT", "ACTIVE_SPEAKER_CLOSURE") for b in plan.beats)
    validate_v3_production_temporal_plan(plan)


def test_stage2_d_e_character_collection_order_identity_independence() -> None:
    """D & E: Reversing Character or binding collection order has ZERO effect on Subject identity."""
    binding_a = SpeakerBinding(speaker_key="char_a", subject_index=2, character_label="Character A", audio_slot_index=2)
    binding_b = SpeakerBinding(speaker_key="char_b", subject_index=1, character_label="Character B", audio_slot_index=1)

    spec_order_1 = _two_speaker_spec().model_copy(
        update={"bindings": (binding_a, binding_b)}
    )
    spec_order_2 = _two_speaker_spec().model_copy(
        update={"bindings": (binding_b, binding_a)}
    )

    mapping_1 = _resolve_visual_subject_by_character(spec_order_1)
    mapping_2 = _resolve_visual_subject_by_character(spec_order_2)

    # In both orders, Character A is Subject 2 and Character B is Subject 1
    assert mapping_1["character a"] == 2
    assert mapping_1["character b"] == 1
    assert mapping_2["character a"] == 2
    assert mapping_2["character b"] == 1


def test_stage2_f_spatial_character_subject_mismatch_fails_closed() -> None:
    """F: SpatialBlockingIntent subject disagrees with ReferenceAuthority -> SPATIAL_CHARACTER_SUBJECT_MISMATCH."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="Hello."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="bad_subject",
                    character_key="zara",  # Zara is Subject 1
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(
                        subject_index=2,  # Disagrees with ReferenceAuthority
                        motion_action="Zara moves.",
                    ),
                ),
            ),
        }
    )
    with pytest.raises(ValueError, match="SPATIAL_CHARACTER_SUBJECT_MISMATCH"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker={"zara": "CHARACTER_A", "mo": "CHARACTER_B"},
        )


def test_stage2_g_spatial_character_reference_unresolved_fails_closed() -> None:
    """G: Character has spatial action but no visual authority -> SPATIAL_CHARACTER_REFERENCE_UNRESOLVED."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="Hello."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="ghost_action",
                    character_key="unknown_ghost",
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(
                        subject_index=3,
                        motion_action="A ghost appears.",
                    ),
                ),
            ),
        }
    )
    with pytest.raises(ValueError, match="SPATIAL_CHARACTER_REFERENCE_UNRESOLVED"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker={"zara": "CHARACTER_A", "mo": "CHARACTER_B"},
        )


def test_stage2_h_multiple_identity_aliases_resolve_to_same_subject() -> None:
    """H: All valid identity aliases converge on the identical Subject index."""
    binding = SpeakerBinding(
        speaker_key="s1",
        subject_index=1,
        character_label="Luca Paguro",
        entity_key="luca",
        subject_key="subject_luca",
        audio_slot_index=1,
    )
    spec = _two_speaker_spec().model_copy(update={"bindings": (binding,)})
    mapping = _resolve_visual_subject_by_character(spec, character_key_by_speaker={"s1": "CHARACTER_1"})

    assert mapping["luca"] == 1
    assert mapping["luca paguro"] == 1
    assert mapping["s1"] == 1
    assert mapping["subject_luca"] == 1
    assert mapping["character_1"] == 1
    assert mapping["subject 1"] == 1


def test_stage2_i_ambiguous_identity_fails_closed() -> None:
    """I: Ambiguous/conflicting identity matches multiple subjects -> fails closed."""
    binding_1 = SpeakerBinding(speaker_key="s1", subject_index=1, character_label="Doppelganger", audio_slot_index=1)
    binding_2 = SpeakerBinding(speaker_key="s2", subject_index=2, character_label="Doppelganger", audio_slot_index=2)
    spec = _two_speaker_spec().model_copy(update={"bindings": (binding_1, binding_2)})

    spec_with_spatial = spec.model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="s1", language="English", text="Who are you?"),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="ambiguous_beat",
                    character_key="Doppelganger",
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(subject_index=1, motion_action="Stares."),
                ),
            ),
        }
    )
    with pytest.raises(ValueError, match="AMBIGUOUS_CHARACTER_IDENTITY"):
        project_temporal_performance_plan_from_clip_spec(
            spec_with_spatial,
            effective_new_footage_sec=5.0,
            character_key_by_speaker={"s1": "CHARACTER_1", "s2": "CHARACTER_2"},
        )


def test_stage2_j_spatial_beat_cannot_split_dialogue_and_closure() -> None:
    """J: SpatialBeat ordering cannot split Dialogue -> Closure adjacency."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="Turn one."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="split_attempt",
                    character_key="zara",
                    timeline_order=105,  # Exactly between dialogue (100) and closure (110)
                    blocking=SpatialBlockingIntent(subject_index=1, motion_action="Crosses during line."),
                ),
            ),
        }
    )
    with pytest.raises(ValueError, match="DIALOGUE_CLOSURE_ADJACENCY_VIOLATION"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker=_CHAR_KEYS,
        )


def test_stage2_k_spatial_timeline_order_backend_owned_rejects_duplicate() -> None:
    """K: Spatial timeline ordering is backend-owned; rejects duplicate orders."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="Turn one."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="spatial_1",
                    character_key="zara",
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(subject_index=1, motion_action="First move."),
                ),
                SpatialBeatIntent(
                    beat_id="spatial_2",
                    character_key="mo",
                    timeline_order=150,  # Duplicate timeline order
                    blocking=SpatialBlockingIntent(subject_index=2, motion_action="Second move."),
                ),
            ),
        }
    )
    with pytest.raises(ValueError, match="GLOBAL_TEMPORAL_ORDER_DUPLICATE"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker=_CHAR_KEYS,
        )


def test_stage2_l_silent_spatial_clip_beat_ordering_and_ending_final() -> None:
    """L: Valid silent spatial Clip produces: OPENING -> Spatial event(s) -> ENDING with ENDING final."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (),
            "intentional_vocal_events": (),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="beat_early",
                    character_key="zara",
                    timeline_order=5,
                    blocking=SpatialBlockingIntent(subject_index=1, motion_action="Steps to shore."),
                ),
                SpatialBeatIntent(
                    beat_id="beat_late",
                    character_key="mo",
                    timeline_order=15,
                    blocking=SpatialBlockingIntent(subject_index=2, motion_action="Follows to dock."),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_for_silent_clip_spec(
        spec,
        effective_new_footage_sec=6.0,
    )
    orders = [b.order for b in plan.beats]
    assert orders == sorted(orders)
    assert plan.beats[0].kind == "OPENING_STATE"
    assert [b.beat_id for b in plan.beats[1:-1]] == ["beat_early", "beat_late"]
    assert plan.beats[-1].kind == "ENDING_STATE"
    assert plan.beats[-1].order > 15
    validate_v3_production_temporal_plan(plan)


@pytest.mark.asyncio
async def test_stage2_m_production_packet_and_prompt_receive_correct_subject_for_spatial_events() -> None:
    """M: End-to-end compose_v3_execution_prompt passes correct Subject identity for spatial events."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (),
            "intentional_vocal_events": (),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="zara_spatial",
                    character_key="zara",
                    timeline_order=10,
                    blocking=SpatialBlockingIntent(
                        subject_index=1,
                        horizontal_zone="RIGHT",
                        motion_action="Zara stands at screen-right.",
                    ),
                ),
            ),
        }
    )
    result = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="Test policy",
        effective_new_footage_sec=5.0,
    )
    assert "<Subject 1>" in result.text
    assert result.frozen.character_placeholder_values["CHARACTER_1"] == "<Subject 1>"
    assert "<Audio" not in result.text


def test_stage2_screen_side_identity_inference_is_zero() -> None:
    """Screen side (LEFT/RIGHT) is purely spatial state and never alters character Subject identity."""
    spec = _two_speaker_spec().model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="zara", language="English", text="Go right."),
            ),
            "spatial_beats": (
                SpatialBeatIntent(
                    beat_id="zara_to_right",
                    character_key="zara",  # Zara is Subject 1
                    timeline_order=150,
                    blocking=SpatialBlockingIntent(
                        subject_index=1,
                        horizontal_zone="RIGHT",  # At right
                        motion_action="Zara at right.",
                    ),
                ),
                SpatialBeatIntent(
                    beat_id="mo_to_left",
                    character_key="mo",  # Mo is Subject 2
                    timeline_order=160,
                    blocking=SpatialBlockingIntent(
                        subject_index=2,
                        horizontal_zone="LEFT",  # At left
                        motion_action="Mo at left.",
                    ),
                ),
            ),
        }
    )
    plan = project_temporal_performance_plan_from_clip_spec(
        spec,
        effective_new_footage_sec=5.0,
        character_key_by_speaker={"zara": "CHARACTER_A", "mo": "CHARACTER_B"},
    )
    beats = {b.beat_id: b for b in plan.beats}
    assert beats["zara_to_right"].spatial_blocking[0].subject_index == 1
    assert beats["zara_to_right"].spatial_blocking[0].horizontal_zone == "RIGHT"
    assert beats["mo_to_left"].spatial_blocking[0].subject_index == 2
    assert beats["mo_to_left"].spatial_blocking[0].horizontal_zone == "LEFT"


def test_stage2_n_forged_caller_visual_authority_fails_closed() -> None:
    """N: Forged caller visual authority conflicting with or inventing subjects outside locked preset fails closed."""
    spec = _two_speaker_spec()  # Zara is Subject 1, Mo is Subject 2

    # 1. Caller attempts to rebind Zara to Subject 7 (disagreeing with locked authority)
    with pytest.raises(ValueError, match="VISUAL_REFERENCE_AUTHORITY_CONFLICT"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker=_CHAR_KEYS,
            visual_reference_authority={"zara": 7},
        )

    # 2. Caller attempts to invent an arbitrary new Subject 9 outside locked reference preset subjects
    with pytest.raises(ValueError, match="VISUAL_REFERENCE_AUTHORITY_CONFLICT"):
        project_temporal_performance_plan_from_clip_spec(
            spec,
            effective_new_footage_sec=5.0,
            character_key_by_speaker=_CHAR_KEYS,
            visual_reference_authority={"unbound_character": 9},
        )


@pytest.mark.asyncio
async def test_v3_multidimensional_camera_and_emotion_survival() -> None:
    """Authored camera (ShotIntent/camera_intent) and emotion (story_intent) survive to draft and final prompt."""
    shot_intent = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="Medium two-shot over map table",
        end_framing="Tight medium push-in on Zara",
        camera_movement="DOLLY_IN",
        movement_target="Zara",
        movement_speed="SLOW",
        subjects_framed=("Zara", "Mo"),
    )
    spec = _two_speaker_spec().model_copy(
        update={
            "story_intent": "suppressed apprehension transforming into resolute confidence",
            "camera": "Slow push-in from medium two-shot to tight medium on Zara.",
            "shot_intent": shot_intent,
        }
    )
    res = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="test policy",
        effective_new_footage_sec=5.0,
        character_key_by_speaker=_CHAR_KEYS,
    )
    # Draft verification
    assert res.frozen.frozen_draft.camera_text
    assert res.frozen.frozen_draft.performance_text
    assert "push-in" in res.frozen.frozen_draft.camera_text.lower() or "dolly" in res.frozen.frozen_draft.camera_text.lower() or "medium" in res.frozen.frozen_draft.camera_text.lower()
    assert "apprehension" in res.frozen.frozen_draft.performance_text.lower() or "confidence" in res.frozen.frozen_draft.performance_text.lower()

    # Final prompt verification
    prompt = res.text
    assert "dolly" in prompt.lower() or "push-in" in prompt.lower() or "medium" in prompt.lower()
    assert "confidence" in prompt.lower() or "resolute" in prompt.lower() or "apprehension" in prompt.lower()
    assert validate_v3_dimension_coverage(res.frozen.frozen_draft, res.frozen.frozen_packet) == ()
    assert evaluate_v3_final_prompt_gates(
        prompt,
        expected_shot_count=1,
        expected_camera_coverage=True,
        expected_emotion_coverage=True,
    ) == ()


@pytest.mark.asyncio
async def test_v3_multidimensional_dimension_absence_is_clean() -> None:
    """Absence of camera/emotion in authority produces clean composition without error or hallucination."""
    spec = _two_speaker_spec().model_copy(
        update={
            "story_intent": "",
            "camera": "Static medium shot.",
            "shot_intent": None,
        }
    )
    res = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="test policy",
        effective_new_footage_sec=5.0,
        character_key_by_speaker=_CHAR_KEYS,
    )
    assert res.frozen.frozen_draft.performance_text == ""
    assert evaluate_v3_final_prompt_gates(
        res.text,
        expected_shot_count=1,
        expected_camera_coverage=False,
        expected_emotion_coverage=False,
    ) == ()


def test_v3_multidimensional_packet_invalidation_on_dimension_change() -> None:
    """Altering camera or emotion authority invalidates packet and plan digests."""
    spec1 = _two_speaker_spec().model_copy(
        update={
            "story_intent": "suppressed apprehension",
            "camera": "Slow push-in.",
            "shot_intent": ShotIntent(shot_purpose="COVERAGE", start_framing="Medium shot", end_framing="Tight medium", camera_movement="DOLLY_IN", movement_target="Zara", movement_speed="SLOW"),
        }
    )
    plan1 = project_temporal_performance_plan_from_clip_spec(
        spec1, effective_new_footage_sec=5.0, character_key_by_speaker=_CHAR_KEYS
    )
    packet1 = project_composition_packet_from_temporal_plan(
        plan1,
        task_role="START",
        has_audio_reference=False,
        style=spec1.style,
        location_environment=spec1.continuity,
        continuity_intent=spec1.continuity,
        camera_intent="Slow push-in.",
        shot_intent=spec1.shot_intent,
        emotion_intent=spec1.story_intent,
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec1.audio,
        music_intent="N/A",
        ending_state_intent=spec1.ending_state,
        dialogue_language="English",
    )

    spec2 = _two_speaker_spec().model_copy(
        update={
            "story_intent": "jubilant celebration",
            "camera": "Slow push-in.",
            "shot_intent": ShotIntent(shot_purpose="COVERAGE", start_framing="Medium shot", end_framing="Tight medium", camera_movement="DOLLY_IN", movement_target="Zara", movement_speed="SLOW"),
        }
    )
    plan2 = project_temporal_performance_plan_from_clip_spec(
        spec2, effective_new_footage_sec=5.0, character_key_by_speaker=_CHAR_KEYS
    )
    packet2 = project_composition_packet_from_temporal_plan(
        plan2,
        task_role="START",
        has_audio_reference=False,
        style=spec2.style,
        location_environment=spec2.continuity,
        continuity_intent=spec2.continuity,
        camera_intent="Slow push-in.",
        shot_intent=spec2.shot_intent,
        emotion_intent=spec2.story_intent,
        character_keys=("CHARACTER_A", "CHARACTER_B"),
        soundscape_intent=spec2.audio,
        music_intent="N/A",
        ending_state_intent=spec2.ending_state,
        dialogue_language="English",
    )

    assert plan1.canonical_sha256() != plan2.canonical_sha256()
    assert packet1.canonical_sha256() != packet2.canonical_sha256()


@pytest.mark.asyncio
async def test_v3_multidimensional_independence_from_motion_and_speech_rate() -> None:
    """Camera and emotion survive regardless of speech rate variation."""
    for srate in (SpeechRate.NATURAL, SpeechRate.FAST, SpeechRate.SLOW):
        shot_intent = ShotIntent(shot_purpose="COVERAGE", start_framing="Medium shot", end_framing="Tight medium", camera_movement="DOLLY_IN", movement_target="Zara", movement_speed="SLOW")
        spec = _two_speaker_spec().model_copy(
            update={
                "story_intent": "steady focus",
                "camera": "Slow push-in.",
                "shot_intent": shot_intent,
                "dialogue_turns": (
                    DialogueTurn(
                        order=1,
                        speaker_key="zara",
                        language="English",
                        text="Testing dialogue across speech rates.",
                        speech_rate=srate,
                        listener_behavior="Mo watches with closed lips.",
                    ),
                ),
            }
        )
        res = await compose_v3_execution_prompt(
            spec,
            composer=FakePromptComposer(),
            composer_policy_text="test policy",
            effective_new_footage_sec=5.0,
            character_key_by_speaker=_CHAR_KEYS,
        )
        assert res.frozen.frozen_draft.performance_text == "steady focus"
        assert "push" in res.text.lower() or "dolly" in res.text.lower()
        assert "steady focus" in res.text.lower()


@pytest.mark.asyncio
async def test_v3_multidimensional_single_shot_continuity() -> None:
    """Moving camera and emotion preserve single-shot continuity without multi-shot splitting."""
    shot_intent = ShotIntent(
        shot_purpose="COVERAGE",
        start_framing="Medium two-shot",
        end_framing="Push-in on Zara",
        camera_movement="DOLLY_IN",
        movement_target="Zara",
        movement_speed="SLOW",
        subjects_framed=("Zara", "Mo"),
    )
    spec = _two_speaker_spec().model_copy(
        update={
            "story_intent": "rising confidence",
            "camera": "Slow push-in.",
            "shot_intent": shot_intent,
        }
    )
    res = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="test policy",
        effective_new_footage_sec=5.0,
        character_key_by_speaker=_CHAR_KEYS,
    )
    assert "[Shot 1]" in res.text
    assert "[Shot 2]" not in res.text
    assert "[Shot 0]" not in res.text


def test_unauthorized_continued_speech_in_summary_is_rejected() -> None:
    packet = _r1_target1_packet()
    base_draft = default_fake_draft(packet)

    # "finishes the thought" in summary_text must be rejected
    bad_summary = base_draft.model_copy(
        update={"summary_text": "[[CHARACTER_1]] speaks the line and finishes the thought."}
    )
    errors = validate_prompt_draft(bad_summary, packet)
    assert any("UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION:summary_text" in err for err in errors)

    # "continues speaking" in summary_text must be rejected
    bad_summary_2 = base_draft.model_copy(
        update={"summary_text": "[[CHARACTER_1]] continues speaking after the line."}
    )
    errors_2 = validate_prompt_draft(bad_summary_2, packet)
    assert any("UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION:summary_text" in err for err in errors_2)

    # Clean summary must pass
    clean_summary = base_draft.model_copy(
        update={"summary_text": "[[CHARACTER_1]] consults an old sea chart, speaks the line, and settles with closed lips."}
    )
    errors_clean = validate_prompt_draft(clean_summary, packet)
    assert not any("UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION" in err for err in errors_clean)


def test_repair_feedback_formats_unauthorized_continued_speech() -> None:
    from h3_studio.production.prompt_composer import _format_generic_repair_feedback
    packet = _r1_target1_packet()
    feedback = _format_generic_repair_feedback(
        ("UNAUTHORIZED_CONTINUED_SPEECH_IMPLICATION:summary_text",), packet=packet
    )
    assert len(feedback) == 1
    assert "Speech boundary rule" in feedback[0]
    assert "summary_text" in feedback[0]


def test_repair_feedback_explains_control_plane_prose_in_model_facing_terms() -> None:
    from h3_studio.production.prompt_composer import _format_generic_repair_feedback

    feedback = _format_generic_repair_feedback(
        ("NO_BACKEND_CONTROL_PLANE_PROSE:detailed_description_text",),
        packet=_r1_target1_packet(),
    )
    assert "direct visual/cinematic instructions" in feedback[0]
    assert "candidate" in feedback[0]
    assert "detailed_description_text" in feedback[0]


@pytest.mark.asyncio
async def test_speaker_closure_beat_asserts_positive_silence() -> None:
    spec = _two_speaker_spec()
    res = await compose_v3_execution_prompt(
        spec,
        composer=FakePromptComposer(),
        composer_policy_text="test policy",
        effective_new_footage_sec=5.0,
        character_key_by_speaker=_CHAR_KEYS,
        speaker_audio_tags={"zara": "<Audio 1>"},
    )
    assert "remaining silent with no further speech" in res.text
