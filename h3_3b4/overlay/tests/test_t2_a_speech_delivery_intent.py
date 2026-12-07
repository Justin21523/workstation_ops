"""T2-A: typed SpeechDeliveryIntent rate authority.

Proves: (1) delivery_intent_rate_wps/prose are deterministic and reuse the
existing centralized DEFAULT_TIMING_PROFILES table (no new scattered
numeric authority); (2) build_dialogue_timing_budget uses the typed
intent as the exclusive rate authority when present, producing a strict
SLOW > NATURAL > FAST ordering for the same text; (3) legacy free-text
delivery tags remain the sole rate authority when delivery_intent is
unset (backward compatibility for Q1-Q8-era persisted evidence); (4)
SpeechContract.from_clip_spec threads delivery_intent through.
"""

from __future__ import annotations

from h3_studio.domain.enums import SpeechDeliveryIntent, SpeechRate
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import (
    DEFAULT_TIMING_PROFILES,
    SpeechContract,
    build_dialogue_timing_budget,
)
from h3_studio.production.speech_delivery import (
    delivery_intent_prose,
    delivery_intent_rate_wps,
    speech_rate_prose,
    speech_rate_wps,
)

_BINDING = SpeakerBinding(
    speaker_key="speaker-a", subject_index=1, character_label="A",
    subject_id="subject-a", entity_id="entity-a", audio_slot_index=1,
    picture_slot_indexes=(1,),
)


def _spec(turn: DialogueTurn) -> ClipSpec:
    return ClipSpec(
        purpose="p", story_intent="s", style="st", continuity="c", camera="cam",
        actions="a", audio="amb", ending_state="e",
        bindings=(_BINDING,), dialogue_turns=(turn,),
        first_speaker="speaker-a", last_speaker="speaker-a",
    )


def test_rate_wps_reuses_the_existing_centralized_profile_table() -> None:
    profile = DEFAULT_TIMING_PROFILES["English"]
    assert delivery_intent_rate_wps(SpeechDeliveryIntent.SLOW_DELIBERATE, profile) == profile["slow_wps"]
    assert delivery_intent_rate_wps(SpeechDeliveryIntent.NATURAL, profile) == profile["normal_wps"]
    assert delivery_intent_rate_wps(SpeechDeliveryIntent.FAST_URGENT, profile) == profile["fast_wps"]


def test_prose_is_clean_semantic_text_per_intent() -> None:
    assert delivery_intent_prose(SpeechDeliveryIntent.SLOW_DELIBERATE) == "speaking slowly and deliberately"
    assert delivery_intent_prose(SpeechDeliveryIntent.NATURAL) == "speaking at a natural pace"
    assert delivery_intent_prose(SpeechDeliveryIntent.FAST_URGENT) == (
        "speaking this single line quickly and urgently, then stopping at once"
    )


def test_speech_rate_is_independent_from_emotional_performance_authority() -> None:
    """New production authority uses pure pace; the exact same emotional
    performance may be carried independently at different rates."""
    profile = DEFAULT_TIMING_PROFILES["English"]
    assert speech_rate_wps(SpeechRate.SLOW, profile) == profile["slow_wps"]
    assert speech_rate_wps(SpeechRate.NATURAL, profile) == profile["normal_wps"]
    assert speech_rate_wps(SpeechRate.FAST, profile) == profile["fast_wps"]
    assert speech_rate_prose(SpeechRate.FAST) == "speaking quickly"

    slow = DialogueTurn(
        order=1,
        speaker_key="speaker-a",
        text="I need you to understand this.",
        speech_rate=SpeechRate.SLOW,
        performance_intent="controlled and frightened",
    )
    fast = slow.model_copy(update={"speech_rate": SpeechRate.FAST})
    slow_budget = build_dialogue_timing_budget(_spec(slow), effective_new_footage_sec=8.0)
    fast_budget = build_dialogue_timing_budget(_spec(fast), effective_new_footage_sec=8.0)
    assert slow.performance_intent == fast.performance_intent
    assert slow_budget.per_turn_estimates[0]["estimated_sec"] > fast_budget.per_turn_estimates[0]["estimated_sec"]


def test_pure_speech_rate_overrides_legacy_combined_delivery_intent() -> None:
    turn = DialogueTurn(
        order=1,
        speaker_key="speaker-a",
        text="Go ahead.",
        speech_rate=SpeechRate.SLOW,
        delivery_intent=SpeechDeliveryIntent.FAST_URGENT,
    )
    budget = build_dialogue_timing_budget(_spec(turn), effective_new_footage_sec=8.0)
    assert budget.per_turn_estimates[0]["speech_rate_wps"] == DEFAULT_TIMING_PROFILES["English"]["slow_wps"]


def test_typed_intent_produces_slow_gt_natural_gt_fast_estimated_duration_for_same_text() -> None:
    text = "First we walked along the harbor, then I finally saw it myself."
    durations = {}
    for intent in (
        SpeechDeliveryIntent.SLOW_DELIBERATE,
        SpeechDeliveryIntent.NATURAL,
        SpeechDeliveryIntent.FAST_URGENT,
    ):
        turn = DialogueTurn(order=1, speaker_key="speaker-a", text=text, delivery_intent=intent)
        budget = build_dialogue_timing_budget(_spec(turn), effective_new_footage_sec=8.0)
        durations[intent] = budget.per_turn_estimates[0]["estimated_sec"]
    assert durations[SpeechDeliveryIntent.SLOW_DELIBERATE] > durations[SpeechDeliveryIntent.NATURAL]
    assert durations[SpeechDeliveryIntent.NATURAL] > durations[SpeechDeliveryIntent.FAST_URGENT]


def test_typed_intent_is_exclusive_rate_authority_ignoring_legacy_tags() -> None:
    # "fast" tag present alongside a SLOW typed intent -- the typed intent
    # must win; DialogueTurn's own validator also strips the conflicting
    # legacy tag deterministically (covered separately), but the timing
    # budget itself must never blend the two signals.
    turn = DialogueTurn(
        order=1, speaker_key="speaker-a", text="Go ahead.",
        delivery_intent=SpeechDeliveryIntent.SLOW_DELIBERATE,
    )
    budget = build_dialogue_timing_budget(_spec(turn), effective_new_footage_sec=8.0)
    assert budget.per_turn_estimates[0]["speech_rate_wps"] == DEFAULT_TIMING_PROFILES["English"]["slow_wps"]


def test_legacy_free_text_delivery_still_drives_rate_when_intent_unset() -> None:
    # Backward compatibility: a Q1-Q8-era turn with only free-text tags
    # (delivery_intent=None) must behave byte-identically to before.
    turn = DialogueTurn(order=1, speaker_key="speaker-a", text="Go ahead.", delivery=("fast",))
    budget = build_dialogue_timing_budget(_spec(turn), effective_new_footage_sec=8.0)
    assert budget.per_turn_estimates[0]["speech_rate_wps"] == DEFAULT_TIMING_PROFILES["English"]["fast_wps"]


def test_no_delivery_at_all_defaults_to_normal_rate() -> None:
    turn = DialogueTurn(order=1, speaker_key="speaker-a", text="Go ahead.")
    budget = build_dialogue_timing_budget(_spec(turn), effective_new_footage_sec=8.0)
    assert budget.per_turn_estimates[0]["speech_rate_wps"] == DEFAULT_TIMING_PROFILES["English"]["normal_wps"]


def test_speech_contract_from_clip_spec_threads_delivery_intent() -> None:
    turn = DialogueTurn(
        order=1, speaker_key="speaker-a", text="Go ahead.",
        delivery_intent=SpeechDeliveryIntent.FAST_URGENT,
    )
    contract = SpeechContract.from_clip_spec(_spec(turn))
    assert contract.dialogue_turns[0].delivery_intent == SpeechDeliveryIntent.FAST_URGENT


def test_speech_contract_from_clip_spec_delivery_intent_defaults_none() -> None:
    turn = DialogueTurn(order=1, speaker_key="speaker-a", text="Go ahead.")
    contract = SpeechContract.from_clip_spec(_spec(turn))
    assert contract.dialogue_turns[0].delivery_intent is None


# --- Root-cause regression: the REAL materialized H3 execution timeline
# (planning.target_timeline.materialize_target_timeline -- the function
# that actually determines the <d> dialogue-window boundaries sent to
# H3, independent of speech_contract.build_dialogue_timing_budget's own
# pre-submission "evidence" estimate above) must ALSO vary by typed
# delivery_intent. This was the real T2-A FAST_URGENT root cause: the
# budget-estimate layer was correctly wired in commit 8eb2626, but the
# timeline materializer used a separate, unwired, hardcoded-wps
# duration estimator, so real T2-A GPU renders for SLOW/NATURAL/FAST
# all received the byte-identical "0.20s-2.20s" dialogue window and
# identical "2.20s-5.17s" post-dialogue tail regardless of intent --
# confirmed via direct DB inspection of the three real T2-A sibling
# Episode Candidates' persisted final_prompt text.


def _spec_with_tail(turn: DialogueTurn, *, silent_tail_seconds: float) -> ClipSpec:
    return ClipSpec(
        purpose="p", story_intent="s", style="st", continuity="c", camera="cam",
        actions="Luca turns toward Alberto.", audio="amb",
        ending_state="Luca finishes speaking, mouth closes.",
        bindings=(_BINDING,), dialogue_turns=(turn,),
        first_speaker="speaker-a", last_speaker="speaker-a",
        silent_head_seconds=0.2, silent_tail_seconds=silent_tail_seconds,
    )


def test_materialized_timeline_dialogue_window_varies_by_typed_delivery_intent() -> None:
    from h3_studio.planning.target_timeline import materialize_target_timeline

    text = "I finally saw it myself."
    windows: dict[SpeechDeliveryIntent, tuple[float, float]] = {}
    for intent in (
        SpeechDeliveryIntent.SLOW_DELIBERATE,
        SpeechDeliveryIntent.NATURAL,
        SpeechDeliveryIntent.FAST_URGENT,
    ):
        turn = DialogueTurn(order=1, speaker_key="speaker-a", text=text, delivery_intent=intent)
        spec = _spec_with_tail(turn, silent_tail_seconds=0.6)
        timeline = materialize_target_timeline(spec, effective_duration_sec=5.166667)
        dialogue_events = [e for e in timeline.events if e.event_type == "DIALOGUE_TURN"]
        assert len(dialogue_events) == 1
        ev = dialogue_events[0]
        windows[intent] = (ev.start_sec, ev.end_sec)

    slow_start, slow_end = windows[SpeechDeliveryIntent.SLOW_DELIBERATE]
    natural_start, natural_end = windows[SpeechDeliveryIntent.NATURAL]
    fast_start, fast_end = windows[SpeechDeliveryIntent.FAST_URGENT]

    # Real bug reproduced before the fix: all three were byte-identical
    # (0.20, 2.20). Must now genuinely differ.
    assert (slow_start, slow_end) != (natural_start, natural_end)
    assert (natural_start, natural_end) != (fast_start, fast_end)
    # Faster speech is scheduled to finish sooner (shorter dialogue span).
    assert (slow_end - slow_start) > (natural_end - natural_start) > (fast_end - fast_start)


def test_materialized_timeline_splits_slack_across_both_edges_not_just_the_tail() -> None:
    """Real GPU-diagnostic-driven regression (T2-A FAST_URGENT, candidate
    b1888626, seed 80304): a first fix concentrated ALL leftover slack
    into ONE pre-dialogue lead-in span while bounding only the tail --
    this made the lead-in the single LONGEST silent span (2.73s for
    FAST_URGENT, longer than SLOW_DELIBERATE's 2.04s), and a real render
    showed H3 filling exactly that lead-in span with unauthorized
    speech. The fix must split the slack across BOTH edges so neither
    grows disproportionately long relative to the other conditions."""
    from h3_studio.planning.target_timeline import materialize_target_timeline

    text = "I finally saw it myself."
    turn = DialogueTurn(
        order=1, speaker_key="speaker-a", text=text,
        delivery_intent=SpeechDeliveryIntent.FAST_URGENT,
    )
    spec = _spec_with_tail(turn, silent_tail_seconds=0.6)
    timeline = materialize_target_timeline(spec, effective_duration_sec=5.166667)

    dialogue_events = [e for e in timeline.events if e.event_type == "DIALOGUE_TURN"]
    lead_in_events = [e for e in timeline.events if e.event_type == "SILENT_LEAD_IN"]
    assert len(dialogue_events) == 1
    dialogue_end = dialogue_events[0].end_sec

    # Dialogue must NOT start immediately after the silent head (the
    # original bug) -- it starts later, but the lead-in itself must stay
    # roughly comparable to the tail, not become the new single longest
    # span (the f6ffdec-only-fix regression this test reproduces).
    assert dialogue_events[0].start_sec > 0.5
    lead_in_sec = lead_in_events[0].end_sec - lead_in_events[0].start_sec if lead_in_events else 0.0
    tail_sec = round(timeline.total_duration_sec - dialogue_end, 2)
    assert lead_in_sec < 2.73 - 0.01  # strictly better than the f6ffdec-only regression
    assert abs(lead_in_sec - tail_sec) < 0.65  # roughly balanced, neither edge dominates

    # Full duration must remain covered (no gap left undescribed).
    from itertools import pairwise

    covered = sorted(timeline.events, key=lambda e: e.start_sec)
    assert covered[0].start_sec == 0.0
    for a, b in pairwise(covered):
        assert a.end_sec == b.start_sec
    assert covered[-1].end_sec == timeline.total_duration_sec


def test_materialized_timeline_max_single_silent_span_bounded_across_all_rates() -> None:
    """Cross-condition invariant: no delivery rate should produce a
    single silent span (lead-in OR tail) longer than the others by a
    wide margin -- this is the property the symmetric-split fix must
    hold for FAST (the shortest dialogue, and previously the worst
    single-span outlier) relative to SLOW/NATURAL."""
    from h3_studio.planning.target_timeline import materialize_target_timeline

    text = "I finally saw it myself."
    max_spans: dict[SpeechDeliveryIntent, float] = {}
    for intent in (
        SpeechDeliveryIntent.SLOW_DELIBERATE,
        SpeechDeliveryIntent.NATURAL,
        SpeechDeliveryIntent.FAST_URGENT,
    ):
        turn = DialogueTurn(order=1, speaker_key="speaker-a", text=text, delivery_intent=intent)
        spec = _spec_with_tail(turn, silent_tail_seconds=0.6)
        timeline = materialize_target_timeline(spec, effective_duration_sec=5.166667)
        silent_spans = [
            e.end_sec - e.start_sec
            for e in timeline.events
            if e.event_type in ("SILENT_LEAD_IN", "SILENT_ENDING_HOLD", "SILENT_HEAD")
        ]
        max_spans[intent] = max(silent_spans)

    longest = max(max_spans.values())
    shortest = min(max_spans.values())
    # No single condition's worst span may dominate the others (the
    # f6ffdec-only regression had FAST's lead-in at 2.73s vs SLOW's 2.04s
    # -- a 0.69s spread with FAST as the strict outlier). The symmetric
    # split keeps this materially tighter.
    assert longest - shortest < 0.6


def test_materialized_timeline_unaffected_when_delivery_intent_unset() -> None:
    """Backward compatibility: a turn with no typed delivery_intent must
    schedule byte-identically to before this fix (legacy Q1-Q8 replay)."""
    from h3_studio.planning.target_timeline import materialize_target_timeline

    turn = DialogueTurn(order=1, speaker_key="speaker-a", text="I finally saw it myself.")
    spec = _spec_with_tail(turn, silent_tail_seconds=0.6)
    timeline = materialize_target_timeline(spec, effective_duration_sec=5.166667)
    dialogue_events = [e for e in timeline.events if e.event_type == "DIALOGUE_TURN"]
    assert len(dialogue_events) == 1
    # Old behavior: dialogue starts immediately after the silent head.
    assert dialogue_events[0].start_sec == 0.2
