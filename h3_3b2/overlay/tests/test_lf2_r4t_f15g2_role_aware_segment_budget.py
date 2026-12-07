"""LF2-R4T-F15-G-P2 (Finding 2) -- workflow-role-aware D1 segment budgets.

Real V5 bug: split_dialogue_turns sized every segment against the CURRENT
(segment-1/START) clip's effective_new_footage_sec (~5.17s -> budget ~4.25s
after overhead), but segments 2+ actually render CONTINUE (~4.25s raw ->
~2.65s available). A segment sized to fit the START budget did not fit its
real CONTINUE render budget. split_dialogue_turns_role_aware fixes this by
taking a caller-supplied budget vector (START budget first, CONTINUE budget
for every segment after) instead of one global number.
"""

from __future__ import annotations

from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding
from h3_studio.production.speech_contract import (
    build_dialogue_timing_budget,
    split_dialogue_turns,
    split_dialogue_turns_role_aware,
)

# Real numbers from the P1 lab finding: START budget ~4.25s available,
# CONTINUE budget ~2.65s available (after fixed overhead).
_START_FOOTAGE_SEC = 5.166667
_CONTINUE_FOOTAGE_SEC = 4.25


def _long_utterance_spec(text: str) -> ClipSpec:
    return ClipSpec(
        purpose="recount",
        story_intent="Luca recounts the whole afternoon in one breath.",
        style="cinematic, late golden hour",
        continuity="remain in the same harbor geography",
        camera="restrained medium two-shot, hold the composition steadily",
        actions="Luca speaks continuously to Alberto, who listens with his lips closed.",
        audio="Harbor water and light wind under the dialogue.",
        ending_state="Luca finishes the whole line; both remain still.",
        # Real P1 CONTINUE-role overhead: 4.25s raw - 0.25s silent head -
        # 0.70s silent tail - 0.65s non-speech action allowance = 2.65s
        # available -- matches the real "available=2.650s" render finding.
        silent_head_seconds=0.25,
        silent_tail_seconds=0.70,
        bindings=(
            SpeakerBinding(
                speaker_key="s1", subject_index=1, character_label="Luca",
                picture_slot_indexes=(1,), audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="s2", subject_index=2, character_label="Alberto",
                picture_slot_indexes=(2,), audio_slot_index=2,
            ),
        ),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text=text),),
    )


def test_segment_2_plus_sized_against_start_budget_does_not_fit_continue_budget() -> None:
    """Reproduce the real bug: the OLD single-budget splitter, given the
    START footage, produces a segment 2 whose word count does not fit the
    real CONTINUE-role budget."""
    text = " ".join(["walked"] * 9)  # 9 words, matches the real V5 case shape
    spec = _long_utterance_spec(text)
    segments = split_dialogue_turns(spec, effective_new_footage_sec=_START_FOOTAGE_SEC)
    assert len(segments) == 1, "old splitter fits all 9 words in one START-sized segment"

    continue_budget = build_dialogue_timing_budget(
        spec, effective_new_footage_sec=_CONTINUE_FOOTAGE_SEC
    )
    # The real quality-gate failure: a segment planned to fit START does not
    # fit the smaller CONTINUE budget it will actually render under.
    assert continue_budget.available_speech_sec < continue_budget.estimated_speech_sec


def test_role_aware_split_sizes_segment_2_plus_against_continue_budget() -> None:
    # 20 words: fits START's ~9-word segment 1, needs 2+ CONTINUE-sized
    # (~7-word) segments for the rest -- long enough to actually need a
    # genuine segment 2, unlike the 9-word case above.
    text = " ".join(["walked"] * 20)
    spec = _long_utterance_spec(text)
    segments = split_dialogue_turns_role_aware(
        spec,
        segment_effective_footage_sec=(_START_FOOTAGE_SEC, _CONTINUE_FOOTAGE_SEC),
    )
    assert len(segments) >= 2, "role-aware splitter must produce more, smaller segments"

    # Every segment after the first must fit the smaller CONTINUE budget.
    for index, segment in enumerate(segments):
        budget_footage = _START_FOOTAGE_SEC if index == 0 else _CONTINUE_FOOTAGE_SEC
        single_turn_spec = _long_utterance_spec(segment.text)
        budget = build_dialogue_timing_budget(
            single_turn_spec, effective_new_footage_sec=budget_footage
        )
        assert budget.estimated_speech_sec <= budget.available_speech_sec + 1e-6, (
            index, segment.text, budget.estimated_speech_sec, budget.available_speech_sec,
        )


def test_role_aware_split_reconstructs_original_utterance_exactly() -> None:
    text = "First we walked the whole length of the harbor and then we stopped to watch the boats"
    spec = _long_utterance_spec(text)
    segments = split_dialogue_turns_role_aware(
        spec,
        segment_effective_footage_sec=(_START_FOOTAGE_SEC, _CONTINUE_FOOTAGE_SEC),
    )
    reconstructed = " ".join(segment.text for segment in segments)
    assert reconstructed == text
    assert all(segment.segment_count == len(segments) for segment in segments)
    assert [segment.segment_index for segment in segments] == list(range(1, len(segments) + 1))
    assert segments[-1].is_final is True
    assert all(not segment.is_final for segment in segments[:-1])


def test_single_short_segment_needs_no_split_even_role_aware() -> None:
    spec = _long_utterance_spec("Marco showed me the harbor.")
    segments = split_dialogue_turns_role_aware(
        spec,
        segment_effective_footage_sec=(_START_FOOTAGE_SEC, _CONTINUE_FOOTAGE_SEC),
    )
    assert len(segments) == 1
    assert segments[0].text == "Marco showed me the harbor."
