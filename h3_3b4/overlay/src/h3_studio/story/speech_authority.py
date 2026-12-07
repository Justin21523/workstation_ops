"""Backend-owned speech requirement authority for Beat planning.

The value lives in the existing Beat ``entry_state_json`` authority envelope
so speech-mode decisions do not require a second persistence model or a
database migration.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SpeechRequirement(StrEnum):
    REQUIRED = "REQUIRED"
    OPTIONAL = "OPTIONAL"
    FORBIDDEN = "FORBIDDEN"


class SpeechRequirementAuthority(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    speech_requirement: SpeechRequirement
    source: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)


class SpeechAuthorityViolation(ValueError):
    """A compiled ClipSpec violates the resolved Beat SpeechRequirement.

    LF2-R4T-F15-G: this is the final executable-boundary check. No caller
    may silently reinterpret this as "try again without the constraint" --
    an authority violation must surface, never be swallowed into an
    unconstrained retry.
    """


def resolved_speech_requirement_from_payload(payload: Mapping[str, Any] | None) -> SpeechRequirement:
    """Read an already-resolved SpeechRequirement off a plain payload dict.

    LF2-R4T-F15-G: shared by every compile-boundary call site
    (``planning/execution_contract.py``, ``planning/service.py``) so the
    resolved value -- typically ``StoryPacket.speech_requirement``,
    populated once by ``resolve_packet_speech_authority`` -- is read the
    same way everywhere instead of each caller re-deriving it. Never
    reaches into mutable DB rows; legacy/missing payloads default to
    OPTIONAL (never REQUIRED or FORBIDDEN).
    """
    raw = (payload or {}).get("speech_requirement")
    try:
        return SpeechRequirement(str(raw))
    except (TypeError, ValueError):
        return SpeechRequirement.OPTIONAL


def assert_speech_requirement_satisfied(
    *,
    is_silent: bool,
    requirement: SpeechRequirement,
) -> None:
    """Enforce REQUIRED/FORBIDDEN against a compiled ClipSpec's silence.

    Generic across any character/Beat/Clip -- takes only the already-
    resolved ``requirement`` (never re-derives it from a mutable packet/DB
    row) and the compiled spec's own ``is_silent`` fact.

    REQUIRED + silent   -> hard failure (SPEECH_REQUIREMENT_REQUIRED_NO_DIALOGUE)
    FORBIDDEN + spoken  -> hard failure (SPEECH_REQUIREMENT_FORBIDS_DIALOGUE)
    OPTIONAL            -> always valid; Stage A may choose either
    """

    if requirement is SpeechRequirement.REQUIRED and is_silent:
        raise SpeechAuthorityViolation(
            "SPEECH_REQUIREMENT_REQUIRED_NO_DIALOGUE: "
            "Beat authority requires speech but the compiled ClipSpec is silent"
        )
    if requirement is SpeechRequirement.FORBIDDEN and not is_silent:
        raise SpeechAuthorityViolation(
            "SPEECH_REQUIREMENT_FORBIDS_DIALOGUE: "
            "Beat authority forbids speech but the compiled ClipSpec has dialogue"
        )


AUTHORITY_KEY = "production_authority"
SPEECH_REQUIREMENT_KEY = "speech_requirement"


def _authority_mapping(beat: Any) -> Mapping[str, Any]:
    if isinstance(beat, Mapping):
        state = beat.get("entry_state_json") or beat.get("entry_state") or {}
    else:
        state = getattr(beat, "entry_state_json", {}) or {}
    if not isinstance(state, Mapping):
        return {}
    raw = state.get(AUTHORITY_KEY, {})
    return raw if isinstance(raw, Mapping) else {}


def beat_speech_requirement(beat: Any) -> SpeechRequirement:
    """Read explicit Beat authority; legacy Beats remain OPTIONAL."""

    value = _authority_mapping(beat).get(SPEECH_REQUIREMENT_KEY)
    try:
        return SpeechRequirement(str(value))
    except (TypeError, ValueError):
        return SpeechRequirement.OPTIONAL


def beat_speech_authority(beat: Any) -> SpeechRequirementAuthority:
    raw = _authority_mapping(beat)
    return SpeechRequirementAuthority(
        speech_requirement=beat_speech_requirement(beat),
        source=str(raw.get("source") or "LEGACY_UNSPECIFIED"),
        version=int(raw.get("version") or 1),
    )


def set_beat_speech_requirement(
    entry_state: Mapping[str, Any] | None,
    requirement: SpeechRequirement | str | None,
    *,
    source: str = "STORY_AUTHORING",
) -> dict[str, Any]:
    """Return an additive entry-state update without mutating the caller."""

    result = dict(entry_state or {})
    if requirement is None:
        return result
    authority = SpeechRequirementAuthority(
        speech_requirement=SpeechRequirement(requirement),
        source=source,
    )
    result[AUTHORITY_KEY] = authority.model_dump(mode="json")
    return result


def resolve_packet_speech_authority(
    beat: Any,
    *,
    authored_dialogue_lines: tuple[dict[str, Any], ...] = (),
) -> SpeechRequirementAuthority:
    """Resolve exact authored dialogue above the Beat default.

    This intentionally does not inspect prose keywords.  An authored line is
    concrete speech authority; otherwise the explicit Beat setting applies.
    """

    authority = beat_speech_authority(beat)
    has_authored_text = any(
        isinstance(item, Mapping) and str(item.get("text") or "").strip()
        for item in authored_dialogue_lines
    )
    if has_authored_text and authority.speech_requirement is not SpeechRequirement.REQUIRED:
        return authority.model_copy(
            update={
                "speech_requirement": SpeechRequirement.REQUIRED,
                "source": "AUTHORED_DIALOGUE",
            }
        )
    return authority


__all__ = [
    "AUTHORITY_KEY",
    "SPEECH_REQUIREMENT_KEY",
    "SpeechAuthorityViolation",
    "SpeechRequirement",
    "SpeechRequirementAuthority",
    "assert_speech_requirement_satisfied",
    "beat_speech_authority",
    "beat_speech_requirement",
    "resolve_packet_speech_authority",
    "resolved_speech_requirement_from_payload",
    "set_beat_speech_requirement",
]
