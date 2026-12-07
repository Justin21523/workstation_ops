"""Shared rejection-reason normalization for every review client."""

from __future__ import annotations

from collections.abc import Iterable

from h3_studio.domain.enums import REVIEW_REASON_LABELS, ReviewReason

_LABEL_TO_VALUE = {
    label.casefold(): reason.value for reason, label in REVIEW_REASON_LABELS.items()
}


def normalize_rejection_reason(value: object) -> str:
    """Normalize an enum value/display label while preserving custom notes."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return ReviewReason(text).value
    except ValueError:
        return _LABEL_TO_VALUE.get(text.casefold(), text)


def build_rejection_reason(
    reasons: Iterable[object] = (), *, free_text: object = None
) -> str:
    """Return stable, de-duplicated reason codes followed by optional notes."""
    normalized: list[str] = []
    seen: set[str] = set()
    for value in reasons:
        reason = normalize_rejection_reason(value)
        if reason and reason not in seen:
            normalized.append(reason)
            seen.add(reason)
    note = str(free_text or "").strip()
    if note and note not in seen:
        normalized.append(note)
    return "; ".join(normalized)


# LF2-R4T-F13 real-production finding (Clip 7, live Luca episode): the
# SILENT-preservation regeneration contract was previously applied whenever
# a rejected Candidate's parent had empty dialogue_turns, regardless of WHY
# it was rejected -- forcing every retry of an accidentally-silent Candidate
# to stay silent even when the Beat's required event genuinely needs real
# dialogue (e.g. "Both begin talking almost at once"). The contract's own
# original purpose (see review_command_service.py) is narrower: prevent a
# Candidate rejected specifically for UNWANTED speech from drifting back
# into vocal actions on retry. Scope the trigger to that actual reason
# instead of the parent's dialogue_turns state alone.
_SPEECH_RELATED_REJECTION_REASONS = frozenset({
    ReviewReason.UNEXPECTED_SPEECH.value,
    ReviewReason.WRONG_SPEAKER.value,
    ReviewReason.SPEAKER_CARRYOVER.value,
    ReviewReason.MOUTH_MISMATCH.value,
    ReviewReason.LIP_SYNC_ISSUE.value,
})


def rejection_indicates_unwanted_speech(reason: object) -> bool:
    """True only when the rejection reason itself names a speech-related
    problem (unexpected/wrong-speaker/carryover/mouth-lip issues) -- not
    merely because the rejected Candidate happened to be silent."""
    text = str(reason or "")
    return any(code in text for code in _SPEECH_RELATED_REJECTION_REASONS)

