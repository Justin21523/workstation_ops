"""LF2-R4T-F13: proposal-level dialogue-leak detection (sections F/G).

Covers moving the check before compilation (bounded-repair reachable, not a
deterministic compiler dead-end) and the short-dialogue false-positive
guard: a bare character name or short exclamation must never trip the
detector on its own.
"""

from __future__ import annotations

from h3_studio.planning.dialogue_leak import find_dialogue_leaks
from h3_studio.planning.quality_gate import validate_clip_quality
from h3_studio.planning.schemas import ClipSpec
from h3_studio.production.speaker_binding import SpeakerBinding


def _spec(*, actions: str, audio: str, dialogue_turns: tuple = ()) -> ClipSpec:
    return ClipSpec(
        purpose="A reunion moment",
        story_intent="Two friends greet each other",
        style="cinematic, late golden hour",
        continuity="continue the same authorized visual moment",
        camera="medium two-shot",
        actions=actions,
        audio=audio,
        ending_state="They stand close together.",
        bindings=(
            SpeakerBinding(
                speaker_key="s1",
                subject_index=1,
                character_label="Alberto",
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
        ),
        dialogue_turns=dialogue_turns,
    )


def test_exact_dialogue_duplicated_in_actions_is_a_leak() -> None:
    from h3_studio.production.speaker_binding import DialogueTurn

    spec = _spec(
        actions="Alberto calls out: I am glad to see him again after so long, and grins widely.",
        audio="harbor water and footsteps",
        dialogue_turns=(
            DialogueTurn(
                order=1,
                speaker_key="s1",
                text="I am glad to see him again after so long",
            ),
        ),
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[turn.model_dump(mode="json") for turn in spec.dialogue_turns],
    )
    assert any(item["field"] == "actions" for item in findings)


def test_narrated_speech_verb_and_quote_is_a_leak_even_without_dialogue_turns() -> None:
    spec = _spec(
        actions="Luca steps back from the hug and looks at Alberto.",
        audio="Luca speaks first with immediate warmth: 'You're here!'",
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[],
    )
    assert any(item["field"] == "audio" for item in findings)


def test_possessive_apostrophe_after_speech_verb_is_not_a_false_positive() -> None:
    """Real production finding (LF2-R4T-F13, Clip 10): 'respond to Luca's
    school story' matched the speech verb 'respond' + the possessive
    apostrophe in "Luca's" and was wrongly flagged as narrated quoted
    speech -- completely ordinary prose, not a leak."""
    spec = _spec(
        actions="ok",
        audio="harbor water and footsteps",
    )
    proposal_fields = spec.model_dump(mode="json")
    proposal_fields["purpose"] = (
        "Execute the event by having Alberto respond to Luca's school story "
        "with genuine, immediate enthusiasm."
    )
    findings = find_dialogue_leaks(proposal_fields=proposal_fields, dialogue_turns=[])
    assert findings == []


def test_bare_short_name_is_not_a_false_positive() -> None:
    from h3_studio.production.speaker_binding import DialogueTurn

    spec = _spec(
        actions="Alberto grins and waves enthusiastically as Luca approaches.",
        audio="harbor water and footsteps",
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Alberto!"),),
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[turn.model_dump(mode="json") for turn in spec.dialogue_turns],
    )
    # "Alberto" (a character's own name) appears in `actions` legitimately --
    # must not be flagged just because the short dialogue line is also
    # "Alberto!".
    assert findings == []


def test_quoted_short_dialogue_is_still_caught() -> None:
    from h3_studio.production.speaker_binding import DialogueTurn

    spec = _spec(
        actions="Luca shouts 'Alberto!' across the street, waving both arms.",
        audio="harbor water and footsteps",
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="Alberto!"),),
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[turn.model_dump(mode="json") for turn in spec.dialogue_turns],
    )
    assert any(item["field"] == "actions" for item in findings)


def test_unquoted_speech_exchange_in_audio_is_a_leak_on_silent_clip() -> None:
    """Real production finding (LF2-R4T-F13 acceptance, Clip 7 candidate 1):
    the audio field narrated an active spoken exchange ('Luca speaks first,
    fast and breathless. Alberto tries to interrupt with a greeting.') with
    no quote marks at all, on a structurally SILENT Clip (dialogue_turns=[]).
    NARRATED_SPEECH_RE alone missed this since it requires a quote."""
    spec = _spec(
        actions="Both mouths remain closed throughout.",
        audio=(
            "Luca speaks first, fast and breathless. Alberto tries to "
            "interrupt with a greeting. They settle into a quick handoff."
        ),
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[],
    )
    assert any(item["field"] == "audio" for item in findings)


def test_ambient_background_sound_in_audio_is_not_a_false_positive() -> None:
    """Environmental sound description ('gulls call out', 'distant market
    chatter') must never trip the unquoted-speech-exchange check -- only a
    capitalized name-like token near a speech verb counts as evidence of a
    named character's dialogue exchange."""
    spec = _spec(
        actions="They stand quietly, taking in the view.",
        audio="Distant gulls call out over the harbor; faint market chatter drifts up from below.",
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[],
    )
    assert findings == []


def test_unquoted_speech_exchange_is_not_flagged_when_dialogue_turns_present() -> None:
    """The audio-field speech-exchange check is scoped to structurally
    SILENT Clips only -- a Clip with real dialogue_turns is not
    self-contradictory just because its audio field also mentions a speech
    verb near a name (that combination is handled by the existing
    duplicated-text/NARRATED_SPEECH_RE checks instead)."""
    from h3_studio.production.speaker_binding import DialogueTurn

    spec = _spec(
        actions="Luca grins.",
        audio="Alberto speaks warmly over the ambient harbor sound.",
        dialogue_turns=(DialogueTurn(order=1, speaker_key="s1", text="You're really here."),),
    )
    findings = find_dialogue_leaks(
        proposal_fields=spec.model_dump(mode="json"),
        dialogue_turns=[turn.model_dump(mode="json") for turn in spec.dialogue_turns],
    )
    assert findings == []


def test_quality_gate_stage_blocks_on_leak_and_passes_when_clean() -> None:
    leaked = _spec(
        actions="ok",
        audio="Alberto responds instantly with playful confidence: 'Obviously!'",
    )
    report = validate_clip_quality(leaked, None)
    assert report.stages["DIALOGUE_FREEFORM_LEAK"].status == "BLOCKING"

    clean = _spec(actions="ok", audio="ambient harbor sound only")
    report2 = validate_clip_quality(clean, None)
    assert report2.stages["DIALOGUE_FREEFORM_LEAK"].status == "PASS"
