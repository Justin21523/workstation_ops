"""LF2-R4T-F14-Q2P-R2: placeholder / non-content dialogue guard.

Q2P-R's real-Qwen holdout showed a structurally valid but non-content line
(``"[Response to reveal]"``) passing every existing quality-gate stage. This
adds a conservative, purely structural (regex-based, no keyword list, no LLM
judge) detector: a turn is rejected only if its ENTIRE stripped text is
exactly ``TODO`` (case-insensitive) or a single bracket/angle-bracket-wrapped
span with nothing outside it -- so a bracket embedded in real prose is never
flagged. Covers ordinary dialogue_turns, the raw DialogueArc proposal
side-channel, and (by construction, since it reuses the same
``validate_clip_quality`` call) ARC_UNDERFILL_REPAIR output.
"""

from __future__ import annotations

from h3_studio.planning.quality_gate import validate_clip_quality
from h3_studio.planning.schemas import ClipSpec

_BASE = {
    "purpose": "advance",
    "story_intent": "decision",
    "style": "cinematic",
    "continuity": "continue",
    "camera": "medium",
    "actions": "look",
    "audio": "room tone",
    "ending_state": "decided",
    "bindings": [
        {
            "speaker_key": "S1",
            "subject_index": 1,
            "character_label": "A",
            "audio_slot_index": 1,
        },
        {
            "speaker_key": "S2",
            "subject_index": 2,
            "character_label": "B",
            "audio_slot_index": 2,
        },
    ],
}


def _spec(**updates: object) -> ClipSpec:
    data: dict[str, object] = dict(_BASE)
    data.update(updates)
    return ClipSpec.model_validate(data)


def test_bracketed_placeholder_rejected_in_ordinary_dialogue_turn() -> None:
    spec = _spec(
        dialogue_turns=[{"order": 1, "speaker_key": "S1", "text": "[Response to reveal]"}],
        first_speaker="S1",
        last_speaker="S1",
    )
    report = validate_clip_quality(spec)
    assert not report.passed
    stage = report.stages["DIALOGUE_PLACEHOLDER_CONTENT"]
    assert stage.status == "BLOCKING"
    assert any("Response to reveal" in issue for issue in stage.issues)


def test_bare_todo_and_angle_bracket_todo_rejected() -> None:
    for text in ("TODO", "todo", "<TODO>", "[Insert dialogue here]", "[Reaction]"):
        spec = _spec(
            dialogue_turns=[{"order": 1, "speaker_key": "S1", "text": text}],
            first_speaker="S1",
            last_speaker="S1",
        )
        report = validate_clip_quality(spec)
        assert report.stages["DIALOGUE_PLACEHOLDER_CONTENT"].status == "BLOCKING", text


def test_bracket_embedded_in_real_sentence_is_preserved() -> None:
    for text in (
        "I wrote [REDACTED] in the notebook.",
        "She literally said '[Response to reveal]' as a joke.",
    ):
        spec = _spec(
            dialogue_turns=[{"order": 1, "speaker_key": "S1", "text": text}],
            first_speaker="S1",
            last_speaker="S1",
        )
        report = validate_clip_quality(spec)
        assert report.stages["DIALOGUE_PLACEHOLDER_CONTENT"].status == "PASS", text


def test_placeholder_rejected_in_raw_dialogue_arc_proposal_side_channel() -> None:
    spec = _spec(
        dialogue_turns=[{"order": 1, "speaker_key": "S1", "text": "Real opening line here."}],
        first_speaker="S1",
        last_speaker="S1",
    )
    object.__setattr__(
        spec,
        "_dialogue_arc_proposal",
        {
            "participants": ["S1", "S2"],
            "turns": [
                {"order": 1, "speaker_key": "S1", "text": "Real opening line here."},
                {"order": 2, "speaker_key": "S2", "text": "[Reaction]"},
            ],
        },
    )
    report = validate_clip_quality(spec)
    stage = report.stages["DIALOGUE_PLACEHOLDER_CONTENT"]
    assert stage.status == "BLOCKING"
    assert any("dialogue_arc_proposal" in issue for issue in stage.issues)


def test_placeholder_failure_is_planning_side_not_h3_render_taxonomy() -> None:
    """The failure must surface through the existing quality-gate stage
    machinery (a planning-side BLOCKING stage), never as an H3 render-time
    error category -- there is no H3-specific code path involved at all."""
    spec = _spec(
        dialogue_turns=[{"order": 1, "speaker_key": "S1", "text": "[Response to reveal]"}],
        first_speaker="S1",
        last_speaker="S1",
    )
    report = validate_clip_quality(spec)
    assert "DIALOGUE_PLACEHOLDER_CONTENT" in report.stages
    assert not report.passed
    for name in report.stages:
        assert "H3" not in name


def test_no_dialogue_turns_never_triggers_placeholder_stage() -> None:
    spec = _spec()
    report = validate_clip_quality(spec)
    assert report.stages["DIALOGUE_PLACEHOLDER_CONTENT"].status == "PASS"
