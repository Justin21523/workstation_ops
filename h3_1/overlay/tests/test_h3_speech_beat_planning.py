"""Tests for LF2 "H3 Production Studio" Q4 LONG_DIALOGUE_MULTI_CLIP repair.

Two confirmed real defects motivated this: (1) the word-count-driven
splitter can freeze a model-facing segment on a bare weak-clause comma
boundary ("First we walked along the harbor wall,") which is not a
locally complete spoken unit; (2) open-ended vocal-continuation prose
("Luca continues explaining...") leaked into the model-facing prompt
outside the exact <d> dialogue event, and one real ASR hallucination
echoed leaked framing text back as unauthorized speech.

``plan_speech_beats`` (production/speech_contract.py) is the new,
separate, conservative closure authority this repair introduces --
``_split_tokens_at_boundary`` is deliberately left completely unmodified
(zero existing callers affected).
"""

from __future__ import annotations

import types

import pytest

from h3_studio.planning.h3_execution_prompt import _clean_model_facing_text
from h3_studio.production.speech_contract import (
    LongDialogueReplanRequired,
    TargetPackingPlan,
    plan_speech_beats,
    reconstruct_speech_beats_lexical_sequence,
    split_dialogue_turns_role_aware,
)

HISTORICAL_RUNON_UTTERANCE = (
    "First we walked along the harbor wall, then Alberto pointed out "
    "toward the water, and I finally saw it myself."
)


def _spec(text: str, *, head: float = 0.2, tail: float = 0.6) -> types.SimpleNamespace:
    turn = types.SimpleNamespace(order=1, speaker_key="s1", text=text)
    return types.SimpleNamespace(
        dialogue_turns=(turn,), silent_head_seconds=head, silent_tail_seconds=tail,
    )


# --- A: multi-sentence monologue -> ordered immutable SpeechBeats ---------


def test_multi_sentence_monologue_becomes_ordered_speech_beats() -> None:
    spec = _spec("I promise it's true. The creature was bigger than our boat. I still can not believe it.")
    beats = plan_speech_beats(spec, segment_effective_footage_sec=(4.25, 4.25, 4.25))
    assert [b.beat_index for b in beats] == [1, 2, 3]
    assert all(b.closure == "SENTENCE_COMPLETE" for b in beats)
    assert beats[0].source_text == "I promise it's true."
    assert beats[1].source_text == "The creature was bigger than our boat."
    assert beats[2].source_text == "I still can not believe it."


# --- B: historical comma-heavy Q4 utterance never freezes an unsafe fragment


def test_historical_q4_runon_sentence_normalizes_safely_never_a_bare_fragment() -> None:
    """The exact real Q4 fixture that produced "First we walked along the
    harbor wall," (a bare comma fragment, historically) must never do so
    again -- it must resolve to SENTENCE_COMPLETE beats via the
    deterministic Path-A comma+conjunction normalization."""
    spec = _spec(HISTORICAL_RUNON_UTTERANCE)
    beats = plan_speech_beats(spec, segment_effective_footage_sec=(4.25, 4.25, 4.25, 4.25))
    for beat in beats:
        assert beat.closure == "SENTENCE_COMPLETE"
        assert not beat.source_text.rstrip().endswith(","), (
            f"beat {beat.beat_index} ends in a bare comma fragment: {beat.source_text!r}"
        )
        assert beat.source_text.rstrip()[-1] in ".!?"
    assert beats[0].source_text == "First we walked along the harbor wall."
    assert beats[1].source_text == "Then Alberto pointed out toward the water."
    assert beats[2].source_text == "And I finally saw it myself."
    assert all(b.normalization_kind == "PUNCTUATION_ONLY" for b in beats)


# --- C: lexical sequence preserved through normalization ------------------


def test_lexical_sequence_preserved_through_normalization() -> None:
    spec = _spec(HISTORICAL_RUNON_UTTERANCE)
    beats = plan_speech_beats(spec, segment_effective_footage_sec=(4.25, 4.25, 4.25, 4.25))
    reconstructed = reconstruct_speech_beats_lexical_sequence(beats)
    import re

    source_words = tuple(re.findall(r"[\w'-]+", HISTORICAL_RUNON_UTTERANCE.casefold()))
    assert reconstructed == source_words


# --- D: LONG_DIALOGUE_REPLAN_REQUIRED when no safe closure exists ---------


def test_replan_required_when_no_sentence_boundary_exists() -> None:
    spec = _spec("we walked the whole afternoon without stopping to rest at all")
    with pytest.raises(LongDialogueReplanRequired) as exc_info:
        plan_speech_beats(spec, segment_effective_footage_sec=(4.25,))
    assert exc_info.value.reason == "SEGMENT_ENDS_WITHOUT_SENTENCE_CLOSURE"


def test_replan_required_when_a_complete_sentence_exceeds_its_beat_budget() -> None:
    spec = _spec("We walked along the entire length of the harbor wall together in the late afternoon sun.")
    with pytest.raises(LongDialogueReplanRequired) as exc_info:
        plan_speech_beats(spec, segment_effective_footage_sec=(4.25,))
    assert "SPEECH_BEAT_EXCEEDS_TARGET_BUDGET" in exc_info.value.reason


def test_no_unsafe_raw_word_count_cut_in_closure_required_mode() -> None:
    """A sentence with no internal punctuation at all that is too long
    must REPLAN, never silently produce a raw word-count-cut fragment
    (unlike the pre-existing split_dialogue_turns_role_aware path, which
    this closure-required path never falls back to)."""
    spec = _spec("Alberto Alberto Alberto Alberto Alberto Alberto Alberto Alberto Alberto Alberto.")
    with pytest.raises(LongDialogueReplanRequired):
        plan_speech_beats(spec, segment_effective_footage_sec=(1.0,))


# --- E/current-target-only: covered at the compiler level (existing tests) -


def test_current_target_only_is_beat_scoped_not_full_monologue() -> None:
    """A caller building a target from beat N must only ever see beat N's
    text -- this is structural (the caller passes one turn's text), proven
    here by asserting plan_speech_beats never mixes beat text together."""
    spec = _spec("First light. Second light. Third light.")
    beats = plan_speech_beats(spec, segment_effective_footage_sec=(4.25, 4.25, 4.25))
    texts = [b.source_text for b in beats]
    assert texts == ["First light.", "Second light.", "Third light."]
    for i, beat in enumerate(beats):
        others = texts[:i] + texts[i + 1 :]
        assert not any(other in beat.source_text for other in others)


# --- G/H: vocal-continuation framing scoped correctly, physical prose safe -


@pytest.mark.parametrize(
    "text",
    [
        "Luca continues walking beside the harbor rail.",
        "The camera continues its slow dolly.",
        "The warm evening light continues across the harbor.",
    ],
)
def test_physical_camera_continuation_prose_survives_cleaning(text: str) -> None:
    assert _clean_model_facing_text(text) == text


@pytest.mark.parametrize(
    "text,forbidden",
    [
        ("Luca continues talking to Alberto.", "continues talking"),
        ("Luca continues explaining what happened.", "continues explaining"),
        ("Luca continues his account of the day.", "continues his account"),
        ("Luca keeps talking about the harbor.", "keeps talking"),
    ],
)
def test_vocal_continuation_prose_is_stripped(text: str, forbidden: str) -> None:
    cleaned = _clean_model_facing_text(text)
    assert forbidden not in cleaned.lower()


# --- TargetPackingPlan: ONE_COMPLETE_SPEECH_BEAT_PER_TARGET baseline ------


def test_target_packing_plan_one_beat_per_target_baseline() -> None:
    spec = _spec("First light. Second light. Third light.")
    beats = plan_speech_beats(spec, segment_effective_footage_sec=(4.25, 4.25, 4.25))
    packing = TargetPackingPlan.one_beat_per_target(beats)
    assert packing.policy == "ONE_COMPLETE_SPEECH_BEAT_PER_TARGET"
    assert packing.target_beat_indexes == ((1,), (2,), (3,))


# --- Regression: split_dialogue_turns_role_aware behavior is unchanged ----


def test_split_dialogue_turns_role_aware_unchanged_comma_fallback_still_used() -> None:
    """The pre-existing renderer-facing segmenter (used by other production
    flows) must be completely unaffected by this repair -- it still
    accepts a comma-tier fallback boundary, proving no global behavior
    change was made to _split_tokens_at_boundary or its existing callers."""
    spec = _spec(HISTORICAL_RUNON_UTTERANCE)
    segments = split_dialogue_turns_role_aware(
        spec, segment_effective_footage_sec=(4.25, 4.25, 4.25, 4.25)
    )
    assert segments[0].text == "First we walked along the harbor wall,"
    assert segments[0].text.endswith(",")
