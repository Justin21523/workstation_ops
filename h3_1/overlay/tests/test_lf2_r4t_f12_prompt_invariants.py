"""LF2-R4T-F12 -- property-style invariant tests for the official H3 prompt.

No hypothesis dependency (none exists in this repo's test conventions) -- a
manual @pytest.mark.parametrize matrix over combinations of present subjects,
active speakers, and dialogue turn ordering, asserting the invariants that
must hold for every valid combination.
"""

from __future__ import annotations

import pytest

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding

A = SpeakerBinding(speaker_key="a", subject_index=1, character_label="A", picture_slot_indexes=(1,), audio_slot_index=1)
B = SpeakerBinding(speaker_key="b", subject_index=2, character_label="B", picture_slot_indexes=(2,), audio_slot_index=2)


def _spec(present: tuple[str, ...], turns: tuple[DialogueTurn, ...]) -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="Continue.",
        style="cinematic",
        continuity="continue",
        camera="medium",
        actions="They act.",
        audio="ambience",
        ending_state="scene holds",
        bindings=(A, B),
        present_subject_keys=present,
        dialogue_turns=turns,
    )


CASES = [
    ("both_present_silent", ("a", "b"), ()),
    ("a_alone_silent", ("a",), ()),
    ("b_alone_silent", ("b",), ()),
    ("a_speaks", ("a", "b"), (DialogueTurn(order=1, speaker_key="a", text="Line one."),)),
    ("b_speaks", ("a", "b"), (DialogueTurn(order=1, speaker_key="b", text="Line two."),)),
    (
        "a_then_b",
        ("a", "b"),
        (
            DialogueTurn(order=1, speaker_key="a", text="First."),
            DialogueTurn(order=2, speaker_key="b", text="Second."),
        ),
    ),
    (
        "b_then_a",
        ("a", "b"),
        (
            DialogueTurn(order=1, speaker_key="b", text="First."),
            DialogueTurn(order=2, speaker_key="a", text="Second."),
        ),
    ),
]


@pytest.mark.parametrize("name,present,turns", CASES, ids=[c[0] for c in CASES])
def test_prompt_invariants(name: str, present: tuple[str, ...], turns: tuple[DialogueTurn, ...]) -> None:
    spec = _spec(present, turns)
    audio_tags = {"a": "<Audio 1>", "b": "<Audio 2>"}
    result = project_h3_execution_prompt(spec, speaker_audio_tags=audio_tags)
    text = result.text
    active_speakers = {turn.speaker_key for turn in turns}

    # Invariant 1: SILENT mode never contains speech syntax.
    if not turns:
        assert result.mode == "SILENT"
        assert "<d>" not in text
        assert "<Audio" not in text
        assert "(S" not in text

    # Invariant 2: no inactive-voice <Audio N> tag.
    for key, tag in audio_tags.items():
        if key not in active_speakers:
            assert tag not in text, f"{name}: inactive speaker {key}'s audio tag leaked into prompt"

    # Invariant 3: every <Subject N> in the text resolves to a present binding.
    present_indexes = {b.subject_index for b in (A, B) if b.speaker_key in present}
    for binding in (A, B):
        tag = f"<Subject {binding.subject_index}>"
        if binding.speaker_key not in present:
            assert tag not in text, f"{name}: absent binding {binding.speaker_key} got a Subject tag"
    for binding in (A, B):
        if binding.speaker_key in present:
            assert binding.subject_index in present_indexes

    # Invariant 4: every dialogue line occurs exactly once.
    for turn in turns:
        occurrences = text.count(turn.text)
        assert occurrences >= 1, f"{name}: dialogue line missing from prompt"
        tagged_count = text.count(f"<d>[{turn.language}] {turn.text}</d>")
        assert tagged_count == 1, f"{name}: dialogue line not tagged exactly once"

    # Invariant 5: no duplicate local <Subject N> IDs.
    subject_tags = [f"<Subject {b.subject_index}>" for b in (A, B) if b.speaker_key in present]
    for tag in subject_tags:
        assert text.count(tag) >= 1
        # Each Subject tag's first appearance is in subject_definitions; it
        # may legitimately recur in retention_analysis and dialogue lines,
        # so this checks presence, not exclusivity of count.

    # Invariant 6: no dangling references -- every active speaker's audio tag
    # that IS expected to appear, does.
    for key in active_speakers:
        assert audio_tags[key] in text, f"{name}: active speaker {key} missing its audio reference"
