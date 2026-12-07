"""LF2-R4T-F14-Q3 sec.19/22 -- speech density and nonverbal vocalization
audit, locked in as regression tests (no behavior change; confirms current
correct behavior rather than rewriting working logic).
"""

from __future__ import annotations

from h3_studio.planning.quality_gate import validate_silent_audio_contract
from h3_studio.planning.schemas import ClipSpec

_BASE = {
    "purpose": "advance", "story_intent": "decision", "style": "cinematic",
    "continuity": "continue", "camera": "medium", "actions": "look",
    "audio": "room tone", "ending_state": "decided",
    "bindings": [{"speaker_key": "S1", "subject_index": 1, "character_label": "A", "audio_slot_index": 1}],
}


def _spec(**updates: object) -> ClipSpec:
    data: dict[str, object] = dict(_BASE)
    data.update(updates)
    return ClipSpec.model_validate(data)


def test_speech_density_has_no_turn_count_ceiling_property_on_clipspec() -> None:
    """ClipSpec.is_silent and the timing budget are seconds-based -- a Clip
    with many short turns is not itself invalid at the domain-model level.
    (A separate defensive CLIPSPEC_BOUNDS sanity ceiling of 6 turns exists
    in quality_gate.py::validate_clip_spec_bounds as a backstop against
    pathological input, not as the primary density control -- documented
    here, not removed, since it predates this batch and is not the seconds-
    based mechanism this ticket protects.)"""
    turns = [{"order": i, "speaker_key": "S1", "text": "Go."} for i in range(1, 5)]
    spec = _spec(dialogue_turns=turns, first_speaker="S1", last_speaker="S1")
    assert len(spec.dialogue_turns) == 4
    assert spec.is_silent is False


def test_intentional_vocal_events_are_audible_never_silent() -> None:
    """A non-lexical vocal event (laugh/chuckle/gasp/sigh/grunt/mumble) is
    structurally distinct from silence -- ClipSpec.is_silent requires BOTH
    empty dialogue_turns AND empty intentional_vocal_events, and
    validate_silent_audio_contract rejects a silent-labeled Clip that still
    carries one."""
    spec = _spec(intentional_vocal_events=["a soft laugh"])
    assert spec.is_silent is False

    # Confirm the deterministic gate actively rejects the contradiction if a
    # Clip is somehow marked silent (dialogue_turns empty) while still
    # carrying a vocal event -- vocal events are never miscategorized as a
    # "silent reaction" purely because they are non-lexical.
    class _FakeSilentSpec:
        is_silent = True
        first_speaker = None
        last_speaker = None
        dialogue_turns = ()
        intentional_vocal_events = ("a soft laugh",)
        audio = "room tone"

    errors = validate_silent_audio_contract(_FakeSilentSpec())  # type: ignore[arg-type]
    assert any("VOCAL_EVENT" in error for error in errors)


def test_genuinely_silent_clip_has_no_vocal_events_or_speakers() -> None:
    spec = _spec()
    assert spec.is_silent is True
    errors = validate_silent_audio_contract(spec)
    assert errors == []
