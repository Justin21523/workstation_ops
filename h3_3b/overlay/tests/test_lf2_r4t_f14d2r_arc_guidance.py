"""D2R regression coverage for the minimal DialogueArc model guidance."""

from __future__ import annotations

from h3_studio.planning.schemas import LLMClipProposal


def test_dialogue_arc_field_is_optional_and_guided() -> None:
    schema = LLMClipProposal.model_json_schema()["properties"]
    arc_description = str(schema["dialogue_arc_proposal"]["description"])
    mode_description = str(schema["dialogue_mode"]["description"])
    # LF2-R4T-F14-Q2: mode selection (NO_DIALOGUE/ORDINARY_DIALOGUE vs
    # MULTI_TURN_ARC, including the silent/action exclusion) now lives on
    # dialogue_mode; dialogue_arc_proposal's own description only documents
    # the multi-Clip exchange shape and its non-authority once that mode is
    # chosen.
    assert "MULTI_TURN_ARC" in mode_description
    assert "multiple Clips" in mode_description
    assert "silent/action" in mode_description
    assert "multi-Clip" in arc_description
    assert "canonical truth" in arc_description
    assert "Luca" not in arc_description
    assert "Alberto" not in arc_description
    assert "Luca" not in mode_description
    assert "Alberto" not in mode_description


def test_simple_clip_contract_remains_valid_without_dialogue_arc() -> None:
    proposal = LLMClipProposal.model_validate(
        {
            "purpose": "A brief reaction",
            "story_intent": "Show a small change in attention.",
            "style": "Warm stylized animation.",
            "continuity": "Continue the same shot.",
            "camera": "Medium shot.",
            "actions": "The character looks toward the harbor.",
            "audio": "Water and a soft breeze.",
            "ending_state": "The character is ready to move.",
        }
    )
    assert proposal.dialogue_arc_proposal is None
