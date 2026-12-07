"""Extensible speech-duration estimation contract (Batch K).

The pre-Batch-K timing model computed a single number per dialogue turn:
``word_count / words_per_second``.  That is a reasonable *bootstrap* metric
for English, but it is architecturally wrong as a universal authority:

* it has no concept of punctuation pauses, explicit pauses, delivery/emotion
  effects, or speaker-handoff cost -- all of which are real contributors to
  how long a line actually takes to speak;
* it has no uncertainty: two identical word counts are treated as exactly
  equally risky, even though a fast/urgent delivery is empirically far less
  reliable than a slow/measured one;
* "words per second" is not a meaningful lexical unit for every language.

This module defines a small estimator *contract* (``SpeechTimingEstimator``)
so a future non-English or non-word-count estimator can be registered by
``language`` without touching any call site.  ``WordsPerSecondEstimator`` is
the concrete English bootstrap implementation, extended with punctuation-pause
and handoff-cost terms and an explicit uncertainty allowance.

Nothing here is a hard numeric authority on its own -- ``build_dialogue_timing_budget``
in ``speech_contract.py`` remains the single call site that turns these
per-turn estimates into a Clip-level feasibility decision.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from h3_studio.production.speech_delivery import delivery_intent_rate_wps, speech_rate_wps

# Sentence-ending punctuation contributes a small natural pause; a comma or
# similar clause break contributes a smaller one.  These are additive,
# conservative estimates, not a prosody model.
DEFAULT_SENTENCE_PAUSE_SEC = 0.25
DEFAULT_CLAUSE_PAUSE_SEC = 0.08
DEFAULT_EXPLICIT_PAUSE_SEC = 0.30
DEFAULT_HANDOFF_COST_SEC = 0.15
DEFAULT_UNCERTAINTY_MARGIN = 0.12

_SENTENCE_END_RE = re.compile(r"[.!?…]")
_CLAUSE_BREAK_RE = re.compile(r"[,;:—]")


@dataclass(frozen=True)
class TurnDurationEstimate:
    """Full breakdown of one dialogue turn's estimated speaking duration.

    ``expected_duration_sec`` is the sum of every additive component below.
    ``safe_duration_sec`` additionally applies ``uncertainty_margin`` and is
    the value hard feasibility checks must use.
    """

    lexical_duration_sec: float
    punctuation_pause_sec: float
    delivery_adjustment_sec: float
    explicit_pause_sec: float
    handoff_cost_sec: float
    uncertainty_margin: float
    word_count: int
    rate_wps: float

    @property
    def expected_duration_sec(self) -> float:
        return (
            self.lexical_duration_sec
            + self.punctuation_pause_sec
            + self.delivery_adjustment_sec
            + self.explicit_pause_sec
            + self.handoff_cost_sec
        )

    @property
    def safe_duration_sec(self) -> float:
        return self.expected_duration_sec * (1.0 + self.uncertainty_margin)


class SpeechTimingEstimator(Protocol):
    """Contract every language/lexical-unit estimator must satisfy."""

    def estimate(
        self,
        turn: Any,
        *,
        profile: dict[str, float],
        is_speaker_change: bool,
        uncertainty_margin: float = DEFAULT_UNCERTAINTY_MARGIN,
    ) -> TurnDurationEstimate:
        ...


def _explicit_pause_seconds(turn: Any) -> float:
    """Sum any explicit pause markers the turn/ClipSpec authoring exposes.

    Today's ``DialogueTurn``/``DialogueTurnSchedule`` models do not carry a
    typed explicit-pause field; this reads one defensively (``explicit_pause_sec``
    or a ``pauses`` sequence of seconds) so a future authoring surface can add
    one without requiring changes to every estimator call site.
    """

    direct = getattr(turn, "explicit_pause_sec", None)
    if isinstance(direct, (int, float)):
        return max(0.0, float(direct))
    pauses = getattr(turn, "pauses", None)
    if isinstance(pauses, (list, tuple)):
        return sum(max(0.0, float(item)) for item in pauses if isinstance(item, (int, float)))
    return 0.0


class WordsPerSecondEstimator:
    """English bootstrap estimator: words/sec plus punctuation/handoff terms.

    This wraps the pre-Batch-K rate-resolution logic (typed ``speech_rate`` >
    typed ``delivery_intent`` > legacy free-text tags > profile default)
    unchanged, and adds the additive pause/handoff components on top so the
    *lexical* portion of the estimate stays numerically compatible with the
    original word-count/wps calculation.
    """

    def __init__(
        self,
        *,
        sentence_pause_sec: float = DEFAULT_SENTENCE_PAUSE_SEC,
        clause_pause_sec: float = DEFAULT_CLAUSE_PAUSE_SEC,
        handoff_cost_sec: float = DEFAULT_HANDOFF_COST_SEC,
    ) -> None:
        self.sentence_pause_sec = sentence_pause_sec
        self.clause_pause_sec = clause_pause_sec
        self.handoff_cost_sec = handoff_cost_sec

    def estimate(
        self,
        turn: Any,
        *,
        profile: dict[str, float],
        is_speaker_change: bool,
        uncertainty_margin: float = DEFAULT_UNCERTAINTY_MARGIN,
    ) -> TurnDurationEstimate:
        text = str(getattr(turn, "text", ""))
        words = len(re.findall(r"\b[\w'-]+\b", text))
        speech_rate = getattr(turn, "speech_rate", None)
        delivery_intent = getattr(turn, "delivery_intent", None)
        if speech_rate is not None:
            rate = speech_rate_wps(speech_rate, profile)
        elif delivery_intent is not None:
            rate = delivery_intent_rate_wps(delivery_intent, profile)
        else:
            delivery = {str(item).casefold() for item in getattr(turn, "delivery", ())}
            rate = profile.get("normal_wps", 2.65)
            if "fast" in delivery or "quick" in delivery:
                rate = profile.get("fast_wps", rate)
            elif "slow" in delivery or "quiet" in delivery:
                rate = profile.get("slow_wps", rate)
        lexical_sec = words / max(rate, 0.1)

        sentence_ends = len(_SENTENCE_END_RE.findall(text))
        clause_breaks = len(_CLAUSE_BREAK_RE.findall(text))
        punctuation_pause = (
            sentence_ends * self.sentence_pause_sec + clause_breaks * self.clause_pause_sec
        )

        return TurnDurationEstimate(
            lexical_duration_sec=lexical_sec,
            punctuation_pause_sec=punctuation_pause,
            delivery_adjustment_sec=0.0,
            explicit_pause_sec=_explicit_pause_seconds(turn),
            handoff_cost_sec=self.handoff_cost_sec if is_speaker_change else 0.0,
            uncertainty_margin=uncertainty_margin,
            word_count=words,
            rate_wps=rate,
        )


# Registry keyed by language so a future non-English/non-word-count estimator
# can be added without touching any call site.  English is the only
# implementation shipped in Batch K.
_ESTIMATOR_REGISTRY: dict[str, SpeechTimingEstimator] = {
    "English": WordsPerSecondEstimator(),
}


def resolve_speech_timing_estimator(language: str) -> SpeechTimingEstimator:
    return _ESTIMATOR_REGISTRY.get(language, _ESTIMATOR_REGISTRY["English"])
