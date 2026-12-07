"""Deterministic planned-ending speaker and mouth consistency checks."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from h3_studio.production.speaker_binding import (
    build_identity_resolution_map,
    resolve_character_identity,
)


def _resolve_character_state(
    speaker_key: str | None,
    *,
    character_states: dict[str, Any],
    by_raw: dict[str, str],
) -> dict[str, Any] | None:
    """Look up ``character_states`` for a speaker/voice-routing key.

    ``character_states`` is canonically keyed by
    ``canonical_character_identity`` (Entity/Character identity), which is a
    *different* namespace from ``speaker_key`` (Speaker.key voice/reference
    routing -- see ``production/speaker_binding.py``'s LF2-R4T-F14-B2 note).
    ``speaker_boundary``'s ``last_speaker``/``active_speaker_at_boundary``
    are speaker keys, so they must be resolved through the binding-derived
    identity map before indexing into ``character_states``. When no bindings
    were supplied (or the key doesn't resolve), fall back to a direct lookup
    for backward compatibility with legacy/test shapes that already key
    ``character_states`` by speaker key.
    """
    if not speaker_key:
        return None
    if by_raw:
        canonical = resolve_character_identity(speaker_key, by_raw, {})
        if canonical is not None and canonical in character_states:
            return character_states.get(canonical)
    return character_states.get(speaker_key)


def validate_ending_state_consistency(
    *,
    speech_mode: str,
    dialogue_turns: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    ending_state: dict[str, Any],
    bindings: Iterable[Any] = (),
) -> list[str]:
    """Validate structured ending facts without interpreting prose heuristically.

    ``bindings`` (the ClipSpec's ``SpeakerBinding`` tuple), when supplied,
    resolves ``speaker_boundary`` speaker keys to the canonical Character
    identity that ``character_states`` is actually keyed by. This is a
    lookup fix only -- it does not change what ``character_states`` is
    keyed by, and remains backward compatible when no bindings are given.
    """

    boundary = ending_state.get("speaker_boundary") or {}
    character_states = ending_state.get("character_states") or {}
    errors: list[str] = []
    turns = list(dialogue_turns)
    expected_last = turns[-1].get("speaker_key") if turns else None
    declared_last = boundary.get("last_speaker")
    active = boundary.get("active_speaker_at_boundary")
    silent_tail = float(boundary.get("silent_tail_seconds") or 0)
    by_raw, _by_index = build_identity_resolution_map(bindings) if bindings else ({}, {})

    if speech_mode == "SILENT":
        if declared_last or active:
            errors.append("ENDING_STATE_SPEAKER_CONTRADICTION: silent ending has an active speaker")
    else:
        if expected_last and declared_last and expected_last != declared_last:
            errors.append("ENDING_STATE_SPEAKER_CONTRADICTION: last_speaker disagrees with final dialogue turn")
        if active and declared_last and active != declared_last and silent_tail <= 0:
            errors.append("ENDING_STATE_SPEAKER_CONTRADICTION: active speaker disagrees with last speaker")

    active_state = _resolve_character_state(active, character_states=character_states, by_raw=by_raw)
    if isinstance(active_state, dict):
        mouth = str(active_state.get("mouth_state") or "").casefold()
        if silent_tail <= 0 and any(token in mouth for token in ("closed", "shut")):
            errors.append("ENDING_STATE_MOUTH_CONTRADICTION: active speaker mouth is closed")
        if silent_tail > 0 and any(
            token in str(active_state.get("speech_state") or "").casefold() for token in ("speaking", "active")
        ):
            errors.append("ENDING_STATE_SILENT_TAIL_CONTRADICTION: speech continues through silent tail")
    if speech_mode == "SILENT" and any(
        token in str(ending_state.get("description") or "").casefold()
        for token in ("speaks", "speaking", "says", "dialogue")
    ):
        errors.append("ENDING_STATE_SPEAKER_CONTRADICTION: silent ending description contains speech")
    if speech_mode == "SILENT":
        for speaker, state in character_states.items():
            if isinstance(state, dict) and any(
                token in str(state.get("speech_state") or "").casefold()
                for token in ("speaking", "active", "vocal")
            ):
                errors.append(
                    f"ENDING_STATE_SPEAKER_CONTRADICTION: silent ending marks {speaker} as vocal"
                )
    if speech_mode == "DIALOGUE" and not turns and (declared_last or active):
        errors.append(
            "ENDING_STATE_SPEAKER_CONTRADICTION: ending declares speech without dialogue turns"
        )
    return errors
