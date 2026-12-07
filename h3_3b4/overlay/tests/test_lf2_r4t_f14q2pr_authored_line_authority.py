"""LF2-R4T-F14-Q2P-R -- request-scoped authored-line (``line_id``) authority.

Root cause (real-Qwen A/B evidence): ``LLMDialogueTurn.line_id`` was a
completely free, unexplained ``str | None`` field with no schema-level
constraint (unlike ``speaker_key``), so a live model occasionally
hallucinated a value that could never resolve against
``packet.authored_dialogue_lines``, and the compiler's line_id-present
branch is exclusive (no fallback), producing a hard
``DIALOGUE_LINE_AUTHORITY_UNRESOLVED`` failure. This closes the gap at the
schema level -- the model can now only ever supply ``null`` or one of the
real backend-authored IDs, mirroring the existing ``speaker_key`` enum
pattern.
"""

from __future__ import annotations

import pytest

from h3_studio.planning.execution_contract import compile_llm_proposal
from h3_studio.planning.schema_builder import build_llm_clip_schema
from h3_studio.planning.schemas import LLMClipProposal, StoryPacket
from h3_studio.planning.service import _authored_line_ids

_BASE = {
    "purpose": "p", "story_intent": "s", "style": "st", "continuity": "c",
    "camera": "cam", "actions": "a", "audio": "au", "ending_state": "e",
}


def _packet_with_authored_line(line_id: str = "d1-long-line") -> StoryPacket:
    return StoryPacket(
        episode_title="t", act_title="a", scene_title="s", beat_title="b",
        goal="g", conflict="c", required_change="r", valid_speakers=("s1", "s2"),
        authored_dialogue_lines=(
            {"line_id": line_id, "speaker_key": "s1", "language": "English", "text": "An authored line."},
        ),
    )


# ---------------------------------------------------------------------------
# Schema-level constraint
# ---------------------------------------------------------------------------


def test_line_id_enum_constrained_when_authored_lines_present() -> None:
    schema = build_llm_clip_schema((), ("s1", "s2"), authored_line_ids=("d1-long-line",))
    line_id_prop = schema["$defs"]["LLMDialogueTurn"]["properties"]["line_id"]
    non_null_branch = next(b for b in line_id_prop["anyOf"] if b.get("type") == "string")
    assert non_null_branch["enum"] == ["d1-long-line"]
    null_branch = next(b for b in line_id_prop["anyOf"] if b.get("type") == "null")
    assert null_branch == {"type": "null"}
    # Still optional/nullable -- a turn need not reference an authored line.
    assert "line_id" not in schema["required"]


def test_line_id_enum_covers_multiple_authored_lines() -> None:
    schema = build_llm_clip_schema((), ("s1", "s2"), authored_line_ids=("line-a", "line-b"))
    line_id_prop = schema["$defs"]["LLMDialogueTurn"]["properties"]["line_id"]
    non_null_branch = next(b for b in line_id_prop["anyOf"] if b.get("type") == "string")
    assert non_null_branch["enum"] == ["line-a", "line-b"]


def test_line_id_unconstrained_when_no_authored_lines() -> None:
    schema = build_llm_clip_schema((), ("s1", "s2"))
    line_id_prop = schema["$defs"]["LLMDialogueTurn"]["properties"]["line_id"]
    for branch in line_id_prop["anyOf"]:
        assert "enum" not in branch


def test_unknown_line_id_structurally_impossible_to_express() -> None:
    """A hallucinated ID outside the authored set cannot even be
    represented by the generated schema's enum branch."""
    schema = build_llm_clip_schema((), ("s1", "s2"), authored_line_ids=("d1-long-line",))
    non_null_branch = next(
        b for b in schema["$defs"]["LLMDialogueTurn"]["properties"]["line_id"]["anyOf"]
        if b.get("type") == "string"
    )
    assert "hallucinated-unknown-id" not in non_null_branch["enum"]


# ---------------------------------------------------------------------------
# _authored_line_ids helper -- single source of truth with the compiler's
# own lookup order (line_id or line_key or id)
# ---------------------------------------------------------------------------


def test_authored_line_ids_prefers_line_id_then_line_key_then_id() -> None:
    packet = StoryPacket(
        episode_title="t", act_title="a", scene_title="s", beat_title="b",
        goal="g", conflict="c", required_change="r", valid_speakers=("s1",),
        authored_dialogue_lines=(
            {"line_id": "explicit-id", "text": "one"},
            {"line_key": "fallback-key", "text": "two"},
            {"id": "last-resort-id", "text": "three"},
            {"text": "no identifier at all"},
        ),
    )
    assert _authored_line_ids(packet) == ("explicit-id", "fallback-key", "last-resort-id")


def test_authored_line_ids_skips_items_without_text() -> None:
    packet = StoryPacket(
        episode_title="t", act_title="a", scene_title="s", beat_title="b",
        goal="g", conflict="c", required_change="r", valid_speakers=("s1",),
        authored_dialogue_lines=({"line_id": "empty-line", "text": ""},),
    )
    assert _authored_line_ids(packet) == ()


def test_authored_line_ids_empty_when_no_authored_lines() -> None:
    packet = StoryPacket(
        episode_title="t", act_title="a", scene_title="s", beat_title="b",
        goal="g", conflict="c", required_change="r", valid_speakers=("s1",),
    )
    assert _authored_line_ids(packet) == ()


# ---------------------------------------------------------------------------
# Compiler-level fail-closed behavior is preserved (defense-in-depth for the
# legacy/json_object-fallback path, which has no schema enforcement).
# ---------------------------------------------------------------------------


def test_compiler_still_resolves_correct_line_id() -> None:
    packet = _packet_with_authored_line("d1-long-line")
    proposal = LLMClipProposal.model_validate({
        **_BASE, "dialogue_mode": "ORDINARY_DIALOGUE",
        "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "whatever the model typed", "line_id": "d1-long-line"}],
    })
    spec = compile_llm_proposal(proposal, packet)
    assert spec.dialogue_turns[0].text == "An authored line."


def test_compiler_still_fails_closed_on_unknown_line_id() -> None:
    """Defense-in-depth: even though the schema now makes this
    unreachable via the structured-output path, the legacy/json_object
    fallback has no schema enforcement -- an unresolvable line_id must
    still hard-fail, never nearest-match."""
    packet = _packet_with_authored_line("d1-long-line")
    proposal = LLMClipProposal.model_validate({
        **_BASE, "dialogue_mode": "ORDINARY_DIALOGUE",
        "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "hallucinated", "line_id": "wrong-id"}],
    })
    with pytest.raises(ValueError, match="DIALOGUE_LINE_AUTHORITY_UNRESOLVED"):
        compile_llm_proposal(proposal, packet)


def test_compiler_positional_fallback_still_works_when_line_id_omitted() -> None:
    packet = _packet_with_authored_line("d1-long-line")
    proposal = LLMClipProposal.model_validate({
        **_BASE, "dialogue_mode": "ORDINARY_DIALOGUE",
        "dialogue_turns": [{"order": 1, "speaker_key": "s1", "text": "whatever the model typed"}],
    })
    spec = compile_llm_proposal(proposal, packet)
    assert spec.dialogue_turns[0].text == "An authored line."
