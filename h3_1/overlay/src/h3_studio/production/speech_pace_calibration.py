"""P12.13 -- Speech pace calibration pipeline (CPU-only data structures; ASR itself runs elsewhere).

Turns TRUSTED, APPROVED render evidence (expected transcript, ASR transcript + word timestamps,
speaker/voice verification, QC flags) into per-(speaker, delivery, language) pace samples, and answers
quantile questions for ``AdaptiveSpeechDurationModel``.  It also satisfies the existing
``speech_calibration.SpeechRateCalibrationProvider`` protocol, so it drops into the existing
``resolve_effective_speech_rate`` path.

Rules:
  * a sample is accepted ONLY from an APPROVED candidate with trustworthy evidence; ANY doubt rejects it
    (ASR confidence, transcript mismatch, missing/extra words, trailing truncation, voice swap, QC flags,
    implausible rate) and the rejection reason is counted, never silently dropped;
  * the measured rate is the speaker's EFFECTIVE rate over the spoken span (first word start -> last word end),
    i.e. it already contains natural punctuation pauses (``includes_punctuation_pauses`` is reported so the
    model does not add them a second time);
  * the store is append-only and versioned (``store_version`` == number of accepted samples); ``rollback``
    returns to any earlier version; the file is never edited in place (atomic replace + backup);
  * below ``MIN_TRUSTED_SAMPLES`` the store returns ``None`` => the caller uses the conservative bootstrap profile.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from h3_studio.production.adaptive_speech_timing import coerce_delivery, count_units

SCHEMA = "p12-13-pace-calibration-v1"
MIN_TRUSTED_SAMPLES = 5
MIN_ASR_CONFIDENCE = 0.80
MAX_TRANSCRIPT_DISTANCE = 0.12          # 1 - similarity of normalised expected vs actual
TAIL_TRUNCATION_GUARD_SEC = 0.12        # speech ending this close to the clip end while words are missing => truncated
PLAUSIBLE_RATE_RANGE = {"word": (0.8, 6.5), "char": (1.5, 9.0), "kana": (2.5, 13.0), "syllable": (1.8, 10.0)}
BLOCKING_QC_FLAGS = frozenset({"SPEAKER_SWAP", "VOICE_SWAP", "AUDIO_TRUNCATED", "TRAILING_SPEECH_TRUNCATED", "ASR_UNTRUSTED", "LISTENER_SPEAKING", "EXTRA_SPEECH", "MISSING_SPEECH"})


@dataclass(frozen=True)
class WordTiming:
    word: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class SpeechObservation:
    source_id: str
    speaker_key: str
    delivery: str | None
    language: str
    expected_text: str
    actual_transcript: str
    words: Sequence[WordTiming]
    clip_new_footage_sec: float
    asr_confidence: float
    voice_identity_verified: bool
    candidate_status: str
    qc_flags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ObservationDecision:
    accepted: bool
    reasons: tuple[str, ...]
    measured_rate: float | None = None
    spoken_span_sec: float | None = None
    units: int | None = None


_NORM = re.compile(r"[^\w぀-ヿ㐀-鿿가-힯]+")


def _norm(text: str) -> str:
    return _NORM.sub(" ", text.casefold()).strip()


def _pieces(text: str, language: str) -> list[str]:
    n = _norm(text)
    return n.split() if language in ("English", "Spanish", "French", "German") else list(n.replace(" ", ""))


def evaluate_observation(obs: SpeechObservation) -> ObservationDecision:
    from h3_studio.production.adaptive_speech_timing import language_pace

    reasons: list[str] = []
    if obs.candidate_status != "APPROVED":
        reasons.append("CANDIDATE_NOT_APPROVED")
    if not obs.voice_identity_verified:
        reasons.append("VOICE_IDENTITY_NOT_VERIFIED_OR_SWAPPED")
    if obs.asr_confidence < MIN_ASR_CONFIDENCE:
        reasons.append("ASR_CONFIDENCE_TOO_LOW")
    flagged = sorted(obs.qc_flags & BLOCKING_QC_FLAGS)
    if flagged:
        reasons.append("QC_FLAGS:" + ",".join(flagged))
    exp, act = _pieces(obs.expected_text, obs.language), _pieces(obs.actual_transcript, obs.language)
    if not act:
        reasons.append("NO_TRANSCRIPT")
    if exp and act:
        sm = SequenceMatcher(a=exp, b=act)
        distance = 1.0 - sm.ratio()
        missing = len(exp) - sum(b.size for b in sm.get_matching_blocks())
        extra = len(act) - sum(b.size for b in sm.get_matching_blocks())
        if distance > MAX_TRANSCRIPT_DISTANCE:
            reasons.append("TRANSCRIPT_MISMATCH")
        if missing > 0 and distance <= MAX_TRANSCRIPT_DISTANCE:
            reasons.append("MISSING_WORDS")
        if extra > 0 and distance <= MAX_TRANSCRIPT_DISTANCE:
            reasons.append("EXTRA_WORDS")
    words = list(obs.words)
    span = None
    if not words:
        reasons.append("NO_WORD_TIMESTAMPS")
    else:
        if any(w.end_s < w.start_s for w in words) or any(b.start_s < a.start_s for a, b in zip(words, words[1:], strict=False)):
            reasons.append("TIMESTAMPS_NOT_MONOTONIC")
        span = words[-1].end_s - words[0].start_s
        if span <= 0.2:
            reasons.append("SPAN_TOO_SHORT")
        if words[-1].end_s >= obs.clip_new_footage_sec - TAIL_TRUNCATION_GUARD_SEC and exp and act and len(act) < len(exp):
            reasons.append("TRAILING_SPEECH_TRUNCATED")
    units = count_units(obs.expected_text, obs.language)
    rate = None
    if span and span > 0.2 and units:
        rate = units / span
        lo, hi = PLAUSIBLE_RATE_RANGE[language_pace(obs.language).unit_kind]
        if not lo <= rate <= hi:
            reasons.append("IMPLAUSIBLE_RATE")
    reasons = list(dict.fromkeys(reasons))
    return ObservationDecision(not reasons, tuple(reasons), round(rate, 4) if rate else None, round(span, 4) if span else None, units)


def _key(speaker: str, delivery: str | None, language: str) -> str:
    return f"{speaker}|{coerce_delivery(delivery)}|{language}"


def _quantile(sorted_xs: Sequence[float], q: float) -> float:
    if len(sorted_xs) == 1:
        return sorted_xs[0]
    pos = q * (len(sorted_xs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_xs) - 1)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


class SpeechPaceCalibrationStore:
    """Append-only, versioned, rollback-able.  ``path=None`` keeps it in memory (tests)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.samples: list[dict[str, Any]] = []
        self.rejected: dict[str, int] = {}
        self.rollbacks: list[dict[str, Any]] = []
        if self.path and self.path.exists():
            data = json.loads(self.path.read_text())
            if data.get("schema") != SCHEMA:
                raise ValueError(f"unsupported calibration schema {data.get('schema')}")
            self.samples, self.rejected, self.rollbacks = data["samples"], data.get("rejected", {}), data.get("rollbacks", [])

    # -- versioning ------------------------------------------------------------------
    @property
    def store_version(self) -> int:
        return len(self.samples)

    @property
    def content_sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.samples, sort_keys=True).encode()).hexdigest()

    def _persist(self) -> None:
        if not self.path:
            return
        payload = {"schema": SCHEMA, "store_version": self.store_version, "content_sha256": self.content_sha256, "samples": self.samples, "rejected": self.rejected, "rollbacks": self.rollbacks}
        if self.path.exists():
            self.path.with_suffix(self.path.suffix + ".bak").write_bytes(self.path.read_bytes())
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=1)
        os.replace(tmp, self.path)

    def rollback(self, to_version: int, reason: str) -> None:
        if not 0 <= to_version <= self.store_version:
            raise ValueError("rollback target outside the stored history")
        self.rollbacks.append({"from_version": self.store_version, "to_version": to_version, "reason": reason, "dropped_source_ids": [s["source_id"] for s in self.samples[to_version:]]})
        self.samples = self.samples[:to_version]
        self._persist()

    # -- ingestion ----------------------------------------------------------------------
    def observe(self, obs: SpeechObservation) -> ObservationDecision:
        decision = evaluate_observation(obs)
        if not decision.accepted:
            for r in decision.reasons:
                name = r.split(":")[0]
                self.rejected[name] = self.rejected.get(name, 0) + 1
            self._persist()
            return decision
        if any(s["source_id"] == obs.source_id for s in self.samples):         # idempotent: the same evidence is never counted twice
            return ObservationDecision(False, ("DUPLICATE_SOURCE",), decision.measured_rate, decision.spoken_span_sec, decision.units)
        self.samples.append({"seq": len(self.samples) + 1, "key": _key(obs.speaker_key, obs.delivery, obs.language), "source_id": obs.source_id, "rate": decision.measured_rate,
                             "units": decision.units, "span_s": decision.spoken_span_sec, "asr_confidence": obs.asr_confidence})
        self._persist()
        return decision

    # -- queries (SpeechRateCalibrationProvider + quantiles) ------------------------------
    def _rates(self, speaker: str, delivery: str | None, language: str) -> list[float]:
        k = _key(speaker, delivery, language)
        return sorted(s["rate"] for s in self.samples if s["key"] == k)

    def sample_count(self, speaker_key: str, delivery: str | None, language: str) -> int:
        return len(self._rates(speaker_key, delivery, language))

    def resolve_rate(self, speaker_key: str, delivery: str | None, language: str) -> float | None:
        rates = self._rates(speaker_key, delivery, language)
        return None if len(rates) < MIN_TRUSTED_SAMPLES else statistics.median(rates)

    def pace_quantiles(self, speaker_key: str, delivery: str | None, language: str) -> Mapping[str, float] | None:
        rates = self._rates(speaker_key, delivery, language)
        if len(rates) < MIN_TRUSTED_SAMPLES:
            return None
        return {"p50_rate": _quantile(rates, 0.5), "p10_rate": _quantile(rates, 0.1), "p90_rate": _quantile(rates, 0.9), "n": float(len(rates)), "confidence": min(1.0, len(rates) / 20.0),
                "includes_punctuation_pauses": 1.0}

    def report(self) -> dict[str, Any]:
        keys = sorted({s["key"] for s in self.samples})
        return {"schema": SCHEMA, "store_version": self.store_version, "content_sha256": self.content_sha256, "min_trusted_samples": MIN_TRUSTED_SAMPLES, "rejected_by_reason": dict(self.rejected),
                "groups": {k: {"n": sum(1 for s in self.samples if s["key"] == k), "trusted": sum(1 for s in self.samples if s["key"] == k) >= MIN_TRUSTED_SAMPLES} for k in keys}, "rollbacks": self.rollbacks}


__all__ = ["SpeechPaceCalibrationStore", "SpeechObservation", "WordTiming", "ObservationDecision", "evaluate_observation", "MIN_TRUSTED_SAMPLES", "SCHEMA"]
