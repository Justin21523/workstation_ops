"""LF2-R4T-F12 -- golden snapshot tests for the official six-section H3 prompt.

Exact-text regression fixtures. project_h3_execution_prompt() is pure and
deterministic given a ClipSpec, so any unintended renderer change shows up as
an exact-text diff here. Renderer changes require an intentional fixture
update in this file, not a silent pass.
"""

from __future__ import annotations

from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


def _binding(key: str, index: int, label: str) -> SpeakerBinding:
    return SpeakerBinding(
        speaker_key=key, subject_index=index, character_label=label,
        picture_slot_indexes=(index,), audio_slot_index=index,
    )


def _spec(
    *,
    bindings: tuple[SpeakerBinding, ...],
    present: tuple[str, ...] = (),
    dialogue_turns: tuple[DialogueTurn, ...] = (),
    actions: str = "The subjects hold their positions.",
) -> ClipSpec:
    return ClipSpec(
        purpose="advance",
        story_intent="Continue the scene.",
        style="cinematic, late golden hour",
        continuity="continue the same authorized visual moment",
        camera="medium shot, minimal drift",
        actions=actions,
        audio="Harbor water and a soft sea breeze.",
        ending_state="The scene holds.",
        bindings=bindings,
        present_subject_keys=present,
        dialogue_turns=dialogue_turns,
    )


A = _binding("a", 1, "Character A")
B = _binding("b", 2, "Character B")


CASES: dict[str, ClipSpec] = {
    "a_silent": _spec(bindings=(A,), present=("a",)),
    "b_silent": _spec(bindings=(B,), present=("b",)),
    "a_and_b_visible_silent": _spec(bindings=(A, B), present=("a", "b")),
    "a_speaks_only": _spec(
        bindings=(A, B), present=("a",),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="I can go."),),
    ),
    "b_speaks_only": _spec(
        bindings=(A, B), present=("b",),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="b", text="Ready."),),
    ),
    "a_to_b_handoff": _spec(
        bindings=(A, B), present=("a", "b"),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="a", text="Go ahead."),
            DialogueTurn(order=2, speaker_key="b", text="On my way."),
        ),
    ),
    "b_to_a_handoff": _spec(
        bindings=(A, B), present=("a", "b"),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="b", text="After you."),
            DialogueTurn(order=2, speaker_key="a", text="Together, then."),
        ),
    ),
    # LF2-R4T-F14-G: a genuine bystander -- both present, only A ever speaks
    # in this Clip -- distinct from a_speaks_only, where B is bound but NOT
    # present at all.
    "a_speaks_b_present_bystander": _spec(
        bindings=(A, B), present=("a", "b"),
        dialogue_turns=(DialogueTurn(order=1, speaker_key="a", text="Stay close."),),
    ),
}


def _render(name: str) -> str:
    spec = CASES[name]
    result = project_h3_execution_prompt(spec, speaker_audio_tags={"a": "<Audio 1>", "b": "<Audio 2>"})
    return result.text


def test_a_silent_golden() -> None:
    # LF2-R4T-F14-G-R: two new lines added within the existing six-section
    # grammar -- a leading "Dramatic objective" sentence in
    # detailed_description (spec.purpose/spec.story_intent, previously never
    # rendered anywhere) and a trailing "Additional authored continuity"
    # line in retention_analysis (spec.continuity, previously never
    # rendered anywhere). Every other line is byte-for-byte unchanged from
    # the pre-G-R golden string.
    assert _render("a_silent") == (
        "subject_definitions:\n"
        "<Subject 1> is Character A from <Picture 1>.\n\n"
        "summary:\n"
        "[reference generation] Continue the same authorized visual moment.\n\n"
        "retention_analysis:\n"
        "<Subject 1>: fully_preserved - preserve identity, clothing, pose continuity, "
        "and physical proportions.\n"
        "Additional authored continuity: continue the same authorized visual moment\n\n"
        "detailed_description:\n"
        "Dramatic objective: advance Continue the scene.\n"
        "cinematic, late golden hour\n"
        "[Shot 1] The subjects hold their positions.\n"
        "The camera uses medium shot, minimal drift. Preserve the exact visual "
        "continuity and end state: The scene holds.. Current authority: authorized "
        "current environment. The visible subjects perform quietly with naturally "
        "closed lips.\n"
        "Execution timeline:\n"
        "0.00s-1.81s: Initial physical action: The subjects hold their positions. All visible subjects perform quietly with naturally closed lips.\n"
        "1.81s-3.62s: Physical reaction and presence continue without vocalization; mouths remain closed and relaxed.\n"
        "3.62s-5.17s: Hold the final physical composition into the boundary: The scene holds. Completely silent subjects; environmental soundscape only.\n\n"
        "overall_soundscape:\n"
        "Harbor water and a soft sea breeze.\n\n"
        "non_diegetic_music:\n"
        "N/A"
    )


def test_a_and_b_visible_silent_golden() -> None:
    text = _render("a_and_b_visible_silent")
    assert "<Subject 1> is Character A from <Picture 1>." in text
    assert "<Subject 2> is Character B from <Picture 2>." in text
    assert "<d>" not in text
    assert "<Audio" not in text
    assert "(S" not in text


def test_a_speaks_only_golden() -> None:
    text = _render("a_speaks_only")
    assert "<Subject 2>" not in text  # B is bound but not present
    assert "<d>[English] I can go.</d>" in text
    assert "(S1)" in text
    assert "<Audio 1>" in text
    assert "<Audio 2>" not in text


def test_b_speaks_only_golden() -> None:
    text = _render("b_speaks_only")
    assert "<Subject 1>" not in text  # A is bound but not present
    assert "<d>[English] Ready.</d>" in text
    # LF2-R4T-F15-G-P2.1: (Sx) is H3-target-local, assigned by actual
    # vocal-event order in THIS Clip -- B is the only speaker here, so B
    # gets (S1), never (S2), regardless of B's backend speaker_key/
    # subject_index. See build_h3_speaker_token_map.
    assert "(S1)" in text
    assert "(S2)" not in text
    assert "<Audio 2>" in text


def test_a_to_b_handoff_golden() -> None:
    text = _render("a_to_b_handoff")
    assert text.index("Go ahead.") < text.index("On my way.")
    assert "<d>[English] Go ahead.</d>" in text
    assert "<d>[English] On my way.</d>" in text


def test_b_to_a_handoff_golden() -> None:
    text = _render("b_to_a_handoff")
    assert text.index("After you.") < text.index("Together, then.")


# ---------------------------------------------------------------------------
# LF2-R4T-F14-G: three real compiler gaps found by the semantic-coverage
# audit, each fixed within the existing six-section grammar. Negative-before
# behavior is documented in the docstring/comment; positive-after is the
# assertion below (pre-fix, none of these three assertions would pass).
# ---------------------------------------------------------------------------


def test_environment_authority_reaches_speech_mode_detailed_description() -> None:
    """Before this fix, `environment_authority` only ever reached SILENT
    mode's detailed_description (see the SILENT-only `env` interpolation in
    the pre-G `project_h3_execution_prompt`); a SPEECH-mode Clip's compiled
    prompt never mentioned it at all, even though the same authority is
    passed identically for every Clip regardless of dialogue mode."""
    spec = CASES["a_speaks_only"]
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={"a": "<Audio 1>"},
        environment_authority={"time_of_day": "storm-lit dusk"},
    )
    assert "time of day: storm-lit dusk." in result.sections["detailed_description"]


def test_intentional_vocal_events_reach_overall_soundscape() -> None:
    """Before this fix, `intentional_vocal_events` was consumed only to pick
    SPEECH vs SILENT mode; the event text itself never appeared in any
    section. Also proves no duplication when the event text already
    appears verbatim in `spec.audio`."""
    spec = _spec(bindings=(A,), present=("a",), actions="A studies the horizon.")
    result = project_h3_execution_prompt(
        spec, speaker_audio_tags={},
        environment_authority=None,
    )
    # baseline: no vocal events authored -> unchanged soundscape, still SILENT.
    assert result.mode == "SILENT"
    assert "sharp gasp" not in result.sections["overall_soundscape"]

    spec_with_event = spec.model_copy(update={"intentional_vocal_events": ("a sharp gasp",)})
    with_event = project_h3_execution_prompt(spec_with_event, speaker_audio_tags={})
    assert with_event.mode == "SPEECH"
    assert "a sharp gasp" in with_event.sections["overall_soundscape"]
    assert with_event.sections["overall_soundscape"].count("a sharp gasp") == 1

    # dedup: the LLM already described the same event in `audio` prose --
    # must not be appended a second time.
    spec_duplicate = spec.model_copy(update={
        "audio": "Harbor water; a sharp gasp cuts through the quiet.",
        "intentional_vocal_events": ("a sharp gasp",),
    })
    deduped = project_h3_execution_prompt(spec_duplicate, speaker_audio_tags={})
    assert deduped.sections["overall_soundscape"].casefold().count("a sharp gasp") == 1


_TURN_SCOPED_LISTENER_TEXT = (
    "During each spoken turn, only the active Subject named immediately before that turn's "
    "<d> line articulates speech; every other present Subject keeps their lips fully closed and "
    "does not form speech syllables"
)
_HANDOFF_TEXT = (
    "When a different Subject becomes the active speaker, the previous speaker's mouth closes "
    "before the new speaker begins."
)


def test_present_bystander_gets_listener_lock_note() -> None:
    """Before this fix, a present-but-never-speaking Subject (a genuine
    bystander, as opposed to a bound-but-absent Subject like B in
    a_speaks_only) received no lips-closed instruction anywhere in the live
    compiler -- that production rule existed only in an orphaned, uncalled
    prompt builder (speaker_binding.py::build_speaker_locked_prompt_blocks).
    """
    text = _render("a_speaks_b_present_bystander")
    assert _TURN_SCOPED_LISTENER_TEXT in text
    # a_speaks_only: B is bound but NOT present -- nothing to instruct.
    assert _TURN_SCOPED_LISTENER_TEXT not in _render("a_speaks_only")


def test_multi_speaker_handoff_gets_turn_scoped_listener_and_handoff_rule() -> None:
    """LF2-R4T-F14-G-R: G's fix protected only a Subject who NEVER speaks in
    the Clip. That is insufficient for a genuine A -> B exchange: during B's
    turn, A is a listener too, even though A also speaks earlier in the same
    Clip. Both the turn-scoped listener rule and a distinct handoff sentence
    must now appear whenever more than one present Subject speaks."""
    text = _render("a_to_b_handoff")
    assert _TURN_SCOPED_LISTENER_TEXT in text
    assert _HANDOFF_TEXT in text
    # a_speaks_only: only one active speaker in the whole Clip -- no fake
    # handoff instruction.
    assert _HANDOFF_TEXT not in _render("a_speaks_only")
