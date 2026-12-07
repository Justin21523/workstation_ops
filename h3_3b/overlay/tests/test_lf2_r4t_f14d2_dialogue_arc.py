"""LF2-R4T-F14-D2 -- DialogueArc domain model: segmentation and structural
validation, pure/deterministic, no DB/HTTP/LLM."""

from __future__ import annotations

import pytest

from h3_studio.production.dialogue_arc import (
    DialogueArcSemanticPoint,
    DialogueArcTurn,
    LLMDialogueArcProposal,
    build_dialogue_arc_plan,
    dialogue_arc_source_hash,
    drop_optional_turns_to_fit,
    plan_dialogue_arc_segments,
    validate_dialogue_arc_structure,
)
from h3_studio.production.speech_contract import _split_tokens_at_boundary


def _turns(*pairs: tuple[str, str], points: tuple[str | None, ...] = ()) -> tuple[DialogueArcTurn, ...]:
    points = points or (None,) * len(pairs)
    return tuple(
        DialogueArcTurn(order=i, speaker_key=speaker, text=text, semantic_point_id=point)
        for i, ((speaker, text), point) in enumerate(zip(pairs, points, strict=True), 1)
    )


def test_llm_proposal_schema_accepts_multi_speaker_multi_turn() -> None:
    proposal = LLMDialogueArcProposal(
        participants=("s1", "s2"),
        turns=_turns(("s1", "Why did you not tell me?"), ("s2", "I was afraid.")),
        must_complete_points=(DialogueArcSemanticPoint(point_id="p1", description="confront"),),
    )
    assert proposal.turns[0].speaker_key == "s1"
    assert proposal.must_complete_points[0].mandatory is True


def test_valid_two_speaker_arc_passes_structural_validation() -> None:
    turns = _turns(
        ("s1", "Why did you not tell me about the storm?"),
        ("s2", "I was afraid you would blame yourself."),
        ("s1", "I could have helped if I had known."),
        ("s2", "I know that now, and I am sorry."),
        points=("p1", "p2", None, "p2"),
    )
    points = (
        DialogueArcSemanticPoint(point_id="p1", description="Luca confronts Alberto", mandatory=True),
        DialogueArcSemanticPoint(point_id="p2", description="Alberto explains and apologizes", mandatory=True),
    )
    arc = build_dialogue_arc_plan(
        continuation_id="arc-1", participants=("s1", "s2"), turns=turns,
        must_complete_points=points, effective_new_footage_sec=4.25,
    )
    assert validate_dialogue_arc_structure(arc) == ()
    assert arc.segments[-1].is_final
    assert sum(1 for s in arc.segments if s.is_final) == 1
    all_turn_texts = [turn.text for segment in arc.segments for turn in segment.turns]
    assert all_turn_texts == [turn.text for turn in turns]


def test_unknown_speaker_is_rejected() -> None:
    turns = (DialogueArcTurn(order=1, speaker_key="s3", text="I should not be here."),)
    arc = build_dialogue_arc_plan(
        continuation_id="arc-2", participants=("s1", "s2"), turns=turns, effective_new_footage_sec=4.25,
    )
    errors = validate_dialogue_arc_structure(arc)
    assert any("DIALOGUE_ARC_UNKNOWN_SPEAKER" in e for e in errors)


def test_missing_mandatory_point_coverage_is_rejected() -> None:
    turns = _turns(("s1", "Just some ordinary line."), ("s2", "Another ordinary line."))
    points = (DialogueArcSemanticPoint(point_id="p1", description="never realized", mandatory=True),)
    arc = build_dialogue_arc_plan(
        continuation_id="arc-3", participants=("s1", "s2"), turns=turns,
        must_complete_points=points, effective_new_footage_sec=4.25,
    )
    errors = validate_dialogue_arc_structure(arc)
    assert any("DIALOGUE_ARC_MANDATORY_POINT_NOT_COVERED" in e for e in errors)


def test_duplicate_turn_text_is_rejected() -> None:
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="I am so sorry about this."),
        DialogueArcTurn(order=2, speaker_key="s2", text="I am so sorry about this."),
    )
    arc = build_dialogue_arc_plan(
        continuation_id="arc-4", participants=("s1", "s2"), turns=turns, effective_new_footage_sec=4.25,
    )
    errors = validate_dialogue_arc_structure(arc)
    assert any("DIALOGUE_ARC_DUPLICATE_TURN_TEXT" in e for e in errors)


def test_tampered_source_hash_is_rejected() -> None:
    turns = _turns(("s1", "One line here."), ("s2", "Another line there."))
    arc = build_dialogue_arc_plan(
        continuation_id="arc-5", participants=("s1", "s2"), turns=turns, effective_new_footage_sec=4.25,
    )
    tampered = arc.model_copy(update={"source_turns_sha256": "0" * 64})
    errors = validate_dialogue_arc_structure(tampered)
    assert any("DIALOGUE_ARC_SOURCE_HASH_MISMATCH" in e for e in errors)


def test_dialogue_arc_source_hash_is_stable_for_identical_turns() -> None:
    turns_a = _turns(("s1", "Same content."))
    turns_b = _turns(("s1", "Same content."))
    assert dialogue_arc_source_hash(turns_a) == dialogue_arc_source_hash(turns_b)


def test_segmentation_never_creates_a_future_turn_leak_or_duplication() -> None:
    turns = _turns(
        ("s1", "First turn of the exchange happens here now."),
        ("s2", "Second turn responds right away with feeling."),
        ("s1", "Third turn pushes back a little bit more."),
        ("s2", "Fourth turn resolves the immediate tension gently."),
    )
    segments = plan_dialogue_arc_segments(turns, must_complete_points=(), optional_points=(), effective_new_footage_sec=4.25)
    seen_orders: list[int] = []
    for segment in segments:
        for turn in segment.turns:
            seen_orders.append(turn.order)
    assert seen_orders == sorted(seen_orders)
    assert len(set(seen_orders)) == len(seen_orders)
    assert set(seen_orders) == {turn.order for turn in turns}


def test_a_single_turn_longer_than_one_segment_budget_splits_at_natural_boundary_not_mid_word() -> None:
    long_text = (
        "During the storm I thought we had lost everything, but then I remembered "
        "what you told me about staying calm and I held on to that."
    )
    turns = (DialogueArcTurn(order=1, speaker_key="s1", text=long_text),)
    segments = plan_dialogue_arc_segments(turns, must_complete_points=(), optional_points=(), effective_new_footage_sec=4.25)
    assert len(segments) > 1
    reconstructed = " ".join(turn.text for segment in segments for turn in segment.turns)
    assert reconstructed.split() == long_text.split()
    for segment in segments:
        for turn in segment.turns:
            assert not turn.text.startswith(" ") and not turn.text.endswith(" ")


def test_optional_turns_are_dropped_before_mandatory_ones_to_fit_runtime() -> None:
    turns = _turns(
        ("s1", "This mandatory line must stay in the arc."),
        ("s2", "This optional aside could be cut if needed."),
        ("s1", "This other mandatory line must also remain."),
        points=("must-a", "opt-a", "must-b"),
    )
    optional = (DialogueArcSemanticPoint(point_id="opt-a", description="nice to have", mandatory=False),)
    kept = drop_optional_turns_to_fit(
        turns, optional_points=optional, max_total_speech_sec=3.0,
    )
    kept_ids = {turn.semantic_point_id for turn in kept}
    assert "must-a" in kept_ids
    assert "must-b" in kept_ids
    assert "opt-a" not in kept_ids


def test_optional_turns_are_kept_when_runtime_is_plentiful() -> None:
    turns = _turns(
        ("s1", "Mandatory line one."),
        ("s2", "Optional aside line."),
        points=("must-a", "opt-a"),
    )
    optional = (DialogueArcSemanticPoint(point_id="opt-a", description="nice to have", mandatory=False),)
    kept = drop_optional_turns_to_fit(turns, optional_points=optional, max_total_speech_sec=100.0)
    assert len(kept) == 2


# LF2-R4T-D2 sec.16/39: the current durable segment representation
# (DialogueContinuationSegmentRecord.dialogue_text: Text NOT NULL, and
# DialogueSegment.text: Field(min_length=1)) cannot express a standalone,
# fully silent segment -- there is no way to persist a zero-turn/empty-text
# segment through the existing D1 state machine without either weakening
# that NOT NULL/min_length=1 contract (a broader D1/D1R change out of scope
# here) or inventing fake speech (explicitly forbidden). This is
# demonstrated, not worked around: arc segmentation never emits a
# zero-turn segment, and "silent reaction" is represented at the closest
# correct layer instead -- a segment's own listener_behavior/subtext fields
# describing what the listener does during/around its speaking turn(s),
# never a fabricated line.
def test_silent_reaction_is_represented_via_listener_behavior_not_fake_dialogue() -> None:
    from pydantic import ValidationError

    from h3_studio.production.dialogue_arc import DialogueArcSegmentPlan

    with pytest.raises(ValidationError):
        DialogueArcSegmentPlan(
            segment_index=1, segment_count=1, turns=(), micro_objective="silent reaction beat",
            estimated_speech_sec=0.0,
        )
    # The correct representation: the NEXT speaking segment documents the
    # silence/reaction that preceded it via listener_behavior, never a
    # fabricated turn.
    segment = DialogueArcSegmentPlan(
        segment_index=1, segment_count=1,
        turns=(DialogueArcTurn(order=1, speaker_key="s2", text="I know that now, and I am sorry."),),
        micro_objective="Alberto breaks a long silence to apologize.",
        listener_behavior="Luca says nothing at first -- a held, uncomfortable silence before Alberto speaks.",
        estimated_speech_sec=2.0,
    )
    assert "silence" in segment.listener_behavior.casefold()
    assert len(segment.turns) == 1


def test_full_silent_beat_inserted_after_marked_turn_preserves_spoken_coverage() -> None:
    """LF2-R4T-F14-Q3: a full silent/reaction beat is its own segment with
    zero spoken turns -- inserting one must never drop, duplicate, or leak
    any of the real spoken turns, and must never be credited with
    satisfying a mandatory semantic point."""
    from h3_studio.production.dialogue_arc import DialogueArcSilentBeat

    turns = (
        DialogueArcTurn(
            order=1, speaker_key="s1", text="I need to tell you something important.",
            semantic_point_id="p1",
            silent_beat_after=DialogueArcSilentBeat(
                micro_objective="Alberto absorbs the news before responding.",
                listener_behavior="Luca watches, saying nothing.",
            ),
        ),
        DialogueArcTurn(order=2, speaker_key="s2", text="I already knew.", semantic_point_id="p2"),
    )
    points = (
        DialogueArcSemanticPoint(point_id="p1", description="reveal", mandatory=True),
        DialogueArcSemanticPoint(point_id="p2", description="response", mandatory=True),
    )
    arc = build_dialogue_arc_plan(
        continuation_id="silent-1", participants=("s1", "s2"), turns=turns,
        must_complete_points=points, effective_new_footage_sec=4.25,
    )
    assert arc.segment_count == 3
    assert [segment.is_silent for segment in arc.segments] == [False, True, False]
    silent_segment = arc.segments[1]
    assert silent_segment.turns == ()
    assert silent_segment.must_complete_point_ids == ()
    assert silent_segment.estimated_speech_sec == pytest.approx(4.25)
    assert arc.segments[-1].is_final is True
    assert sum(1 for segment in arc.segments if segment.is_final) == 1

    errors = validate_dialogue_arc_structure(arc)
    assert errors == (), errors

    # Exact spoken-turn coverage: both real turns present exactly once,
    # nothing invented, nothing dropped.
    all_texts = [text for segment in arc.segments for text in (t.text for t in segment.turns)]
    assert all_texts == ["I need to tell you something important.", "I already knew."]


def test_silent_beat_as_the_final_segment_is_marked_final() -> None:
    from h3_studio.production.dialogue_arc import DialogueArcSilentBeat

    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="That is everything I wanted to say."),
        DialogueArcTurn(
            order=2, speaker_key="s2", text="Understood.",
            silent_beat_after=DialogueArcSilentBeat(
                micro_objective="A long, wordless beat closes the exchange.",
            ),
        ),
    )
    arc = build_dialogue_arc_plan(
        continuation_id="silent-2", participants=("s1", "s2"), turns=turns,
        effective_new_footage_sec=4.25,
    )
    assert arc.segments[-1].is_silent is True
    assert arc.segments[-1].is_final is True
    assert sum(1 for segment in arc.segments if segment.is_final) == 1
    errors = validate_dialogue_arc_structure(arc)
    assert errors == (), errors


def test_natural_boundary_prefers_sentence_over_nearby_comma() -> None:
    # A comma sits just before the search window's end, but a full sentence
    # boundary exists earlier in the same window -- the sentence boundary
    # must win.
    text = "I was scared, confused, and overwhelmed. Then, slowly, I calmed down."
    tokens = text.split()
    pieces = _split_tokens_at_boundary(tokens, max_words=8)
    assert pieces[0].endswith(".")
    assert pieces[0] == "I was scared, confused, and overwhelmed."
    reconstructed = " ".join(pieces)
    assert reconstructed.split() == tokens


def test_natural_boundary_falls_back_to_clause_when_no_sentence_boundary_in_window() -> None:
    text = "I was scared, confused, overwhelmed, tired, and hungry after all that running"
    tokens = text.split()
    pieces = _split_tokens_at_boundary(tokens, max_words=6)
    assert pieces[0].endswith(",")
    reconstructed = " ".join(pieces)
    assert reconstructed.split() == tokens


def test_natural_boundary_never_splits_mid_word() -> None:
    text = "supercalifragilisticexpialidocious is a very long word indeed to test"
    tokens = text.split()
    pieces = _split_tokens_at_boundary(tokens, max_words=3)
    for piece in pieces:
        for word in piece.split():
            assert word in tokens


def test_optional_point_never_realized_does_not_block_arc_completion() -> None:
    """sec.21: an arc missing OPTIONAL point coverage must still validate --
    optional points are never hard exit blockers, unlike mandatory ones."""
    turns = _turns(("s1", "A mandatory beat right here."), points=("must-a",))
    must = (DialogueArcSemanticPoint(point_id="must-a", description="required", mandatory=True),)
    optional = (DialogueArcSemanticPoint(point_id="opt-a", description="never realized", mandatory=False),)
    arc = build_dialogue_arc_plan(
        continuation_id="arc-optional", participants=("s1",), turns=turns,
        must_complete_points=must, optional_points=optional, effective_new_footage_sec=4.25,
    )
    assert validate_dialogue_arc_structure(arc) == ()
