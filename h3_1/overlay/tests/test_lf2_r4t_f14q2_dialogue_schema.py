"""Q2: spoken text must be representable by the timing-aware contract."""

from h3_studio.planning.schema_builder import build_llm_clip_schema


def test_dialogue_turns_is_explicit_for_silent_and_speaking_proposals() -> None:
    schema = build_llm_clip_schema(())
    assert "dialogue_turns" in schema["required"]
    assert schema["properties"]["dialogue_turns"]["type"] == "array"


def test_dialogue_turn_requirement_does_not_change_event_choice_authority() -> None:
    schema = build_llm_clip_schema(("event-a", "event-b"))
    assert "dialogue_turns" in schema["required"]
    assert schema["properties"]["proposed_realized_event_ids"]["items"]["enum"] == [
        "event-a", "event-b"
    ]
