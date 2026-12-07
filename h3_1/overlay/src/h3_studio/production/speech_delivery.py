"""Deterministic rate/prose authority for typed speech-delivery intent.

Backend remains the sole timing authority: the LLM/typed input selects only
the semantic :class:`SpeechDeliveryIntent` value, never a numeric rate. Rate
values live in the one existing centralized timing table
(``production.speech_contract.DEFAULT_TIMING_PROFILES``) -- no new numeric
authority is introduced here.
"""

from __future__ import annotations

from h3_studio.domain.enums import SpeechDeliveryIntent, SpeechRate

_PROFILE_KEY_BY_INTENT: dict[SpeechDeliveryIntent, str] = {
    SpeechDeliveryIntent.SLOW_DELIBERATE: "slow_wps",
    SpeechDeliveryIntent.NATURAL: "normal_wps",
    SpeechDeliveryIntent.FAST_URGENT: "fast_wps",
}

_PROSE_BY_INTENT: dict[SpeechDeliveryIntent, str] = {
    SpeechDeliveryIntent.SLOW_DELIBERATE: "speaking slowly and deliberately",
    SpeechDeliveryIntent.NATURAL: "speaking at a natural pace",
    # H3-1 (P2): H3-0 found "this single line ... then stopping at once" next to short lines in a 5 s clip
    # coincided with garbled extra speech; keep only the pace/urgency descriptor (rate stays in the timing table).
    SpeechDeliveryIntent.FAST_URGENT: "brisk, urgent pace",
}

_PROFILE_KEY_BY_RATE: dict[SpeechRate, str] = {
    SpeechRate.SLOW: "slow_wps",
    SpeechRate.NATURAL: "normal_wps",
    SpeechRate.FAST: "fast_wps",
}

_PROSE_BY_RATE: dict[SpeechRate, str] = {
    SpeechRate.SLOW: "speaking slowly",
    SpeechRate.NATURAL: "speaking at a natural pace",
    SpeechRate.FAST: "speaking quickly",
}


def delivery_intent_rate_wps(
    intent: SpeechDeliveryIntent, profile: dict[str, float]
) -> float:
    """Deterministic words-per-second rate for ``intent`` under ``profile``.

    ``profile`` is one language entry from
    ``production.speech_contract.DEFAULT_TIMING_PROFILES`` (or an
    equivalent override), e.g. ``{"normal_wps": 2.65, "fast_wps": 3.05,
    "slow_wps": 2.15}``.
    """

    key = _PROFILE_KEY_BY_INTENT[intent]
    return float(profile.get(key, profile.get("normal_wps", 2.65)))


def delivery_intent_prose(intent: SpeechDeliveryIntent) -> str:
    """Clean, semantic model-facing phrase for ``intent``."""

    return _PROSE_BY_INTENT[intent]


def speech_rate_wps(rate: SpeechRate, profile: dict[str, float]) -> float:
    """Resolve pure rate authority through the existing timing profile."""

    key = _PROFILE_KEY_BY_RATE[rate]
    return float(profile.get(key, profile.get("normal_wps", 2.65)))


def speech_rate_prose(rate: SpeechRate) -> str:
    """Model-facing rate phrase with no emotional interpretation."""

    return _PROSE_BY_RATE[rate]
