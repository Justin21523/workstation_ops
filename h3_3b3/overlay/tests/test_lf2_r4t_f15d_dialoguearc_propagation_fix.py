"""LF2-R4T-F15-D sec.4: DialogueArc ordinary (non-silent) segment-2+
performance-direction propagation -- confirmed empty in F15-A/F15-B/F15-C's
own audit trail; fixed here at the real upstream producer
(plan_dialogue_arc_segments::_flush), never by adding another downstream
merge layer.
"""

from __future__ import annotations

from h3_studio.production.dialogue_arc import (
    DialogueArcTurn,
    build_dialogue_arc_plan,
    dialogue_arc_source_hash,
)

EFFECTIVE_FOOTAGE = 30.0  # generous: keeps every turn in its own natural grouping for these tests


def _plan(turns, **kwargs):
    return build_dialogue_arc_plan(
        continuation_id="c1",
        participants=tuple(dict.fromkeys(t.speaker_key for t in turns)),
        turns=turns,
        effective_new_footage_sec=EFFECTIVE_FOOTAGE,
        **kwargs,
    )


def test_ordinary_segment_performance_intent_derived_from_real_turn_data() -> None:
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Where were you last night?", performance_intent="probing, guarded"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was at the harbor, thinking.", performance_intent="defensive, quiet"),
    )
    plan = _plan(turns)
    assert len(plan.segments) >= 1
    ordinary = [s for s in plan.segments if not s.is_silent]
    assert ordinary
    for segment in ordinary:
        assert segment.performance_intent != ""
        assert segment.micro_objective != "Continue the exchange toward its intended purpose."


def test_ordinary_segment_listener_behavior_derived_from_real_turn_data() -> None:
    turns = (
        DialogueArcTurn(
            order=1, speaker_key="s1", text="I never meant to hurt you.",
            listener_reaction_expectation="B looks away, jaw tight",
        ),
        DialogueArcTurn(order=2, speaker_key="s2", text="Then why did you leave?"),
    )
    plan = _plan(turns)
    ordinary = [s for s in plan.segments if not s.is_silent]
    assert any(s.listener_behavior != "" for s in ordinary)


def test_ordinary_segment_subtext_derived_from_real_turn_data() -> None:
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="It's fine.", subtext="It is not fine."),
        DialogueArcTurn(order=2, speaker_key="s2", text="Okay."),
    )
    plan = _plan(turns)
    ordinary = [s for s in plan.segments if not s.is_silent]
    assert any(s.subtext != "" for s in ordinary)


def test_ordinary_segment_relationship_delta_target_from_arc_level_progression() -> None:
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Where were you last night?"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was at the harbor, thinking."),
    )
    plan = _plan(turns, relationship_progression="trust erodes, then partially repairs")
    ordinary = [s for s in plan.segments if not s.is_silent]
    assert all(s.relationship_delta_target == "trust erodes, then partially repairs" for s in ordinary)


def test_multiple_turns_in_one_segment_combine_compatible_direction_deduped() -> None:
    # Short turns that fit comfortably in one segment's generous budget.
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Wait.", performance_intent="urgent"),
        DialogueArcTurn(order=2, speaker_key="s2", text="What?", performance_intent="urgent"),
        DialogueArcTurn(order=3, speaker_key="s1", text="Never mind.", performance_intent="retreating"),
    )
    plan = _plan(turns)
    ordinary = [s for s in plan.segments if not s.is_silent]
    assert len(ordinary) == 1
    segment = ordinary[0]
    assert "urgent" in segment.performance_intent
    assert "retreating" in segment.performance_intent
    # Deduped -- "urgent" appears only once despite two turns sharing it.
    assert segment.performance_intent.count("urgent") == 1


def test_no_fabricated_filler_when_no_direction_supplied_at_all() -> None:
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Where were you last night?"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was at the harbor, thinking."),
    )
    plan = _plan(turns)
    ordinary = [s for s in plan.segments if not s.is_silent]
    for segment in ordinary:
        assert segment.performance_intent == ""
        assert segment.micro_objective == "Continue the exchange toward its intended purpose."


def test_exact_authored_dialogue_preserved_regardless_of_direction_fields() -> None:
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Where were you last night?", performance_intent="probing"),
        DialogueArcTurn(order=2, speaker_key="s2", text="I was at the harbor, thinking.", subtext="lying"),
    )
    plan = _plan(turns)
    all_text = [t.text for segment in plan.segments for t in segment.turns]
    assert "Where were you last night?" in all_text
    assert "I was at the harbor, thinking." in all_text
    assert plan.source_turns_sha256 == dialogue_arc_source_hash(turns)


def test_long_value_truncated_never_exceeds_schema_max_length() -> None:
    long_intent = "x" * 500
    turns = (
        DialogueArcTurn(order=1, speaker_key="s1", text="Line one.", performance_intent=long_intent[:240]),
        DialogueArcTurn(order=2, speaker_key="s2", text="Line two.", performance_intent=long_intent[:240]),
    )
    # Force both into the same segment with a generous budget; even though
    # the two per-turn values are identical (deduped to one copy), prove the
    # join+truncate path never raises a pydantic validation error.
    plan = _plan(turns)
    for segment in plan.segments:
        assert len(segment.performance_intent) <= 400
        assert len(segment.micro_objective) <= 400
