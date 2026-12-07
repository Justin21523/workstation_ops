"""P12.13 -- Adaptive Speech Timing (CPU-only, no persistence, no model calls).

Replaces "N English words is the permanent limit" with a duration MODEL that is
language-, speaker- and delivery-aware and that reports an expected (P50-like)
and a safe (P90-like) duration.  It plugs into the EXISTING allocator
(``dialogue_arc.plan_dialogue_arc_segments``) and the EXISTING compile gate
(``speech_contract.build_dialogue_timing_budget``); it does not replace either.

Single-source-of-truth rules (no double counting):
  * AVAILABLE speech seconds come ONLY from ``speech_contract.compute_available_speech_seconds``
    (handoff, listener reaction, camera movement, non-speech action, silent head/tail are
    deducted THERE, once).
  * A turn's duration estimate here therefore contains NO handoff / camera / reaction time:
    only lexical time, punctuation pauses, delivery pauses, explicit dramatic pauses and
    non-verbal vocalisation.

Legacy-gate consistency: the production compile gate still decides BLOCK/PASS from the legacy
lexical estimate (words / speech-rate wps).  While ``legacy_gate_consistent`` is True (default) the
model never assumes a speaking rate FASTER than that gate would, so anything the allocator
declares feasible also passes the gate; a slower (more conservative) rate is always honoured.
``diagnostics.rate_capped_by_legacy_gate`` records every turn where a faster calibrated or
profile rate was held back, which is the evidence for an Owner decision on the gate patch.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from h3_studio.domain.enums import SpeechRate
from h3_studio.production.speech_contract import (
    DEFAULT_TIMING_PROFILES,
    compute_available_speech_seconds,
)
from h3_studio.production.speech_delivery import speech_rate_wps

MODEL_VERSION = "p12-13-adaptive-timing-v1"
VOICE_CONFIG_SCHEMA = "p12-13-voice-pace-v1"


# ---------------------------------------------------------------------------
# Delivery profiles (extensible): the LLM may SUGGEST one; the model decides what it costs.
# ---------------------------------------------------------------------------
class DeliveryProfile(StrEnum):
    NORMAL = "NORMAL"
    FAST = "FAST"
    SLOW = "SLOW"
    EXCITED = "EXCITED"
    HESITANT = "HESITANT"
    WHISPERED = "WHISPERED"
    URGENT = "URGENT"
    SOBBING = "SOBBING"


@dataclass(frozen=True)
class DeliveryModifier:
    """rate_scale multiplies the speaker's baseline rate; clause_pause_extra_sec is added per
    clause break; extra_margin widens the safety margin for fragile deliveries; legacy_rate is the
    pace class the production gate understands for this delivery (a gate input, never a license)."""

    rate_scale: float
    clause_pause_extra_sec: float
    extra_margin: float
    legacy_rate: SpeechRate
    fast: bool = False


DELIVERY_MODIFIERS: dict[str, DeliveryModifier] = {
    "NORMAL": DeliveryModifier(1.00, 0.00, 0.00, SpeechRate.NATURAL),
    "FAST": DeliveryModifier(1.15, 0.00, 0.04, SpeechRate.FAST, fast=True),
    "SLOW": DeliveryModifier(0.80, 0.04, 0.00, SpeechRate.SLOW),
    "EXCITED": DeliveryModifier(1.10, 0.00, 0.05, SpeechRate.FAST, fast=True),
    "HESITANT": DeliveryModifier(0.82, 0.14, 0.06, SpeechRate.SLOW),
    "WHISPERED": DeliveryModifier(0.88, 0.04, 0.03, SpeechRate.SLOW),
    "URGENT": DeliveryModifier(1.18, 0.00, 0.06, SpeechRate.FAST, fast=True),
    "SOBBING": DeliveryModifier(0.72, 0.22, 0.10, SpeechRate.SLOW),
}


def coerce_delivery(value: str | DeliveryProfile | None) -> str:
    """Unknown labels are NORMAL (never an exception, never faster than NORMAL)."""
    if value is None:
        return "NORMAL"
    key = str(value).strip().upper()
    return key if key in DELIVERY_MODIFIERS else "NORMAL"


def delivery_from_speech_rate(rate: SpeechRate | None) -> str:
    return {None: "NORMAL", SpeechRate.NATURAL: "NORMAL", SpeechRate.SLOW: "SLOW", SpeechRate.FAST: "FAST"}[rate]


# ---------------------------------------------------------------------------
# Language profiles: what a "unit" is and how fast a NORMAL speaker covers units per second.
# Bootstrap values are deliberately conservative guesses (flagged bootstrap=True) until calibrated.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LanguagePace:
    language: str
    unit_kind: Literal["word", "char", "kana", "syllable"]
    normal_units_per_sec: float
    sentence_pause_sec: float = 0.25
    clause_pause_sec: float = 0.08
    bootstrap: bool = True


def _english_pace() -> LanguagePace:
    return LanguagePace("English", "word", float(DEFAULT_TIMING_PROFILES["English"]["normal_wps"]), bootstrap=False)


LANGUAGE_PACES: dict[str, LanguagePace] = {
    "English": _english_pace(),
    "Spanish": LanguagePace("Spanish", "word", 2.7),
    "French": LanguagePace("French", "word", 2.6),
    "German": LanguagePace("German", "word", 2.3),
    "Chinese": LanguagePace("Chinese", "char", 3.9, 0.30, 0.10),
    "Japanese": LanguagePace("Japanese", "kana", 6.0, 0.30, 0.10),
    "Korean": LanguagePace("Korean", "syllable", 4.6, 0.28, 0.09),
}

_WORD_RE = re.compile(r"\b[\w'-]+\b")
_SENTENCE_END = re.compile(r"[.!?…。！？]")
_CLAUSE_BREAK = re.compile(r"[,;:—,;:、，；：]")
_HAN = re.compile(r"[一-鿿㐀-䶿]")
_KANA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힯]")


def detect_language(text: str, default: str = "English") -> str:
    """Script-based detection, deterministic.  Mixed text uses the dominant script of its letters."""
    han, kana, hangul = len(_HAN.findall(text)), len(_KANA.findall(text)), len(_HANGUL.findall(text))
    if kana and kana >= han * 0.3:
        return "Japanese"
    if hangul and hangul >= max(han, kana):
        return "Korean"
    if han:
        return "Chinese"
    return default


def language_pace(language: str) -> LanguagePace:
    return LANGUAGE_PACES.get(language, LANGUAGE_PACES["English"])


def count_units(text: str, language: str) -> int:
    pace = language_pace(language)
    if pace.unit_kind == "word":
        return len(_WORD_RE.findall(text))
    if pace.unit_kind == "char":
        return len(_HAN.findall(text)) + len(re.findall(r"\b[A-Za-z0-9']+\b", _HAN.sub(" ", text)))   # embedded Latin words count as words
    if pace.unit_kind == "kana":
        return len(_KANA.findall(text)) + len(_HAN.findall(text)) * 2                                 # a kanji is read with ~2 mora on average
    return len(_HANGUL.findall(text)) + len(re.findall(r"\b[A-Za-z0-9']+\b", _HANGUL.sub(" ", text)))


def tokenize_for_split(text: str, language: str) -> list[str]:
    """Indivisible pieces for semantic splitting: words for space-delimited scripts, single characters
    (with trailing punctuation attached to the previous character) for CJK.  ''.join(tokens) / ' '.join
    restore the exact original text via ``join_tokens``."""
    if language_pace(language).unit_kind == "word":
        return text.split()
    tokens: list[str] = []
    for ch in text:
        if ch.isspace():
            continue
        if tokens and unicodedata.category(ch).startswith("P"):
            tokens[-1] += ch
        else:
            tokens.append(ch)
    return tokens


def join_tokens(tokens: Sequence[str], language: str) -> str:
    return (" " if language_pace(language).unit_kind == "word" else "").join(tokens)


def alias_tokens_for_boundary(tokens: Sequence[str]) -> list[str]:
    """Stand-ins that keep only the punctuation class the existing boundary tiers look at
    (``speech_contract._split_tokens_at_boundary``), so full-width CJK punctuation is honoured without
    modifying that function.  One alias per token, same length."""
    out: list[str] = []
    for tok in tokens:
        tail = tok[-1] if tok else ""
        mapped = {"。": ".", "！": "!", "？": "?", "；": ";", "：": ":", "，": ",", "、": ","}.get(tail, tail)
        out.append("w" + (mapped if mapped in ".!?;:—," else ""))
    return out


# ---------------------------------------------------------------------------
# Voice / pace configuration (Owner-controllable, validated, hashable)
# ---------------------------------------------------------------------------
class SafetyProfile(StrEnum):
    CONSERVATIVE = "CONSERVATIVE"
    STANDARD = "STANDARD"
    PERFORMANCE = "PERFORMANCE"


# P90 margin applied on top of the expected duration when the estimate is NOT calibrated.
BOOTSTRAP_MARGIN: dict[str, float] = {"CONSERVATIVE": 0.30, "STANDARD": 0.20, "PERFORMANCE": 0.12}
CALIBRATED_MARGIN: dict[str, float] = {"CONSERVATIVE": 0.12, "STANDARD": 0.08, "PERFORMANCE": 0.05}
MIN_SCALE, MAX_SCALE = 0.55, 1.60


class VoicePaceProfile(BaseModel):
    """One character's voice pace.  ``baseline_scale`` is relative to the language's NORMAL rate;
    ``min_scale``/``max_scale`` bound what the planner may EVER assume for this voice (a hard
    ceiling on LLM-suggested speed)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    speaker_key: str = Field(default="*", min_length=1, max_length=160)
    baseline_scale: float = Field(default=1.0, ge=MIN_SCALE, le=MAX_SCALE)
    min_scale: float = Field(default=0.7, ge=MIN_SCALE, le=MAX_SCALE)
    max_scale: float = Field(default=1.25, ge=MIN_SCALE, le=MAX_SCALE)
    allow_fast: bool = True
    delivery_scale_overrides: dict[str, float] = Field(default_factory=dict)
    pause_scale: float = Field(default=1.0, ge=0.5, le=2.5)
    handoff_min_gap_sec: float = Field(default=0.0, ge=0.0, le=2.0)
    safety_profile: SafetyProfile = SafetyProfile.STANDARD
    calibration_enabled: bool = True
    language: str | None = None

    @model_validator(mode="after")
    def _ranges(self) -> VoicePaceProfile:
        if not self.min_scale <= self.baseline_scale <= self.max_scale:
            raise ValueError("VOICE_PACE_BASELINE_OUTSIDE_TRUSTED_RANGE")
        for key, value in self.delivery_scale_overrides.items():
            if key.upper() not in DELIVERY_MODIFIERS:
                raise ValueError(f"VOICE_PACE_UNKNOWN_DELIVERY_OVERRIDE: {key}")
            if not MIN_SCALE <= value <= MAX_SCALE:
                raise ValueError(f"VOICE_PACE_OVERRIDE_OUT_OF_RANGE: {key}={value}")
        return self


class VoicePaceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = VOICE_CONFIG_SCHEMA
    config_version: str = "bootstrap-1"
    default: VoicePaceProfile = Field(default_factory=VoicePaceProfile)
    speakers: dict[str, VoicePaceProfile] = Field(default_factory=dict)

    def profile_for(self, speaker_key: str) -> VoicePaceProfile:
        return self.speakers.get(speaker_key, self.default)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()

    @classmethod
    def load(cls, path: Path) -> VoicePaceConfig:
        return cls.model_validate_json(Path(path).read_text())

    def save_new(self, path: Path) -> None:
        if Path(path).exists():
            raise FileExistsError(f"{path} exists (voice pace config is never overwritten in place)")
        Path(path).write_text(self.model_dump_json(indent=1))


# ---------------------------------------------------------------------------
# Estimates
# ---------------------------------------------------------------------------
class RateCalibration(Protocol):
    """What the model needs from a calibration source (see speech_pace_calibration.py)."""

    def pace_quantiles(self, speaker_key: str, delivery: str | None, language: str) -> Mapping[str, float] | None: ...

    def sample_count(self, speaker_key: str, delivery: str | None, language: str) -> int: ...


@dataclass(frozen=True)
class AdaptiveTurnEstimate:
    speaker_key: str
    language: str
    delivery: str
    units: int
    unit_kind: str
    rate_units_per_sec: float
    rate_source: Literal["CALIBRATED", "BOOTSTRAP"]
    lexical_sec: float
    punctuation_pause_sec: float
    delivery_pause_sec: float
    explicit_pause_sec: float
    nonverbal_sec: float
    expected_duration_sec: float
    safe_duration_sec: float
    margin_used: float
    calibration_confidence: float
    calibration_samples: int
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.__dict__.items()}


@dataclass(frozen=True)
class SegmentTimingAssessment:
    """validation_status = FEASIBLE | SPLIT_REQUIRED | REPLAN_REQUIRED ; utilization is advisory only."""

    available_speech_seconds: float
    expected_total_sec: float
    safe_total_sec: float
    timing_margin_sec: float
    p50_feasible: bool
    p90_feasible: bool
    validation_status: str
    calibration_confidence: float
    utilization_ratio: float
    utilization_class: str
    handoffs: int


def classify_utilization(expected_speech_sec: float, available_sec: float, *, silent: bool = False) -> tuple[float, str]:
    """Soft rhythm descriptor.  Never a failure by itself: low density is a creative choice."""
    if silent or expected_speech_sec <= 0:
        return 0.0, "SILENT_REACTION"
    ratio = expected_speech_sec / available_sec if available_sec > 0 else math.inf
    if ratio < 0.35:
        return ratio, "ACTION_HEAVY"
    if ratio < 0.75:
        return ratio, "BALANCED"
    return ratio, "DIALOGUE_HEAVY"


class AdaptiveSpeechDurationModel:
    def __init__(
        self,
        voice_config: VoicePaceConfig | None = None,
        calibration: RateCalibration | None = None,
        *,
        language: str = "English",
        legacy_gate_consistent: bool = True,
        timing_profiles: Mapping[str, Mapping[str, float]] | None = None,
        auto_detect_language: bool = True,
    ) -> None:
        self.voice_config = voice_config or VoicePaceConfig()
        self.calibration = calibration
        self.default_language = language
        self.legacy_gate_consistent = legacy_gate_consistent
        self.timing_profiles = dict(timing_profiles or DEFAULT_TIMING_PROFILES)
        self.auto_detect_language = auto_detect_language
        self.diagnostics: dict[str, Any] = {"rate_capped_by_legacy_gate": [], "rate_clamped_to_voice_range": [], "fast_disallowed": [], "unknown_delivery": []}

    # -- identity for evidence -------------------------------------------------
    @property
    def fingerprint(self) -> dict[str, Any]:
        return {"model_version": MODEL_VERSION, "voice_config_sha256": self.voice_config.sha256, "voice_config_version": self.voice_config.config_version,
                "legacy_gate_consistent": self.legacy_gate_consistent, "calibration": type(self.calibration).__name__ if self.calibration else "BOOTSTRAP_ONLY"}

    def resolve_language(self, text: str, language: str | None = None) -> str:
        if language and language != "auto":
            return language
        return detect_language(text, self.default_language) if self.auto_detect_language else self.default_language

    # -- core -------------------------------------------------------------------
    def _legacy_rate_units(self, language: str, delivery: str) -> float | None:
        """The rate the production compile gate assumes (English only: that gate is word/wps based)."""
        if language != "English":
            return None
        profile = self.timing_profiles.get("English", DEFAULT_TIMING_PROFILES["English"])
        return float(speech_rate_wps(DELIVERY_MODIFIERS[delivery].legacy_rate, dict(profile)))

    def estimate_text(
        self,
        text: str,
        speaker_key: str,
        *,
        delivery: str | DeliveryProfile | None = "NORMAL",
        language: str | None = None,
        explicit_pause_sec: float = 0.0,
        nonverbal_sec: float = 0.0,
    ) -> AdaptiveTurnEstimate:
        lang = self.resolve_language(text, language)
        pace = language_pace(lang)
        raw_delivery = str(delivery).strip().upper() if delivery is not None else "NORMAL"
        d_key = coerce_delivery(delivery)
        if raw_delivery not in DELIVERY_MODIFIERS and raw_delivery != "NORMAL":
            self.diagnostics["unknown_delivery"].append(raw_delivery)
        mod = DELIVERY_MODIFIERS[d_key]
        voice = self.voice_config.profile_for(speaker_key)
        notes: list[str] = []
        units = count_units(text, lang)

        scale = voice.baseline_scale * voice.delivery_scale_overrides.get(d_key, mod.rate_scale)
        if mod.fast and not voice.allow_fast:
            scale = min(scale, voice.baseline_scale)
            self.diagnostics["fast_disallowed"].append((speaker_key, d_key))
            notes.append("FAST_DELIVERY_DISALLOWED_FOR_VOICE")
        clamped_scale = max(voice.min_scale, min(scale, voice.max_scale))
        if clamped_scale != scale:
            self.diagnostics["rate_clamped_to_voice_range"].append((speaker_key, d_key, scale, clamped_scale))
            notes.append("RATE_CLAMPED_TO_VOICE_TRUSTED_RANGE")
        bootstrap_rate = pace.normal_units_per_sec * clamped_scale

        q = None
        samples = 0
        if self.calibration is not None and voice.calibration_enabled:
            samples = self.calibration.sample_count(speaker_key, d_key, lang)
            q = self.calibration.pace_quantiles(speaker_key, d_key, lang)
        calibrated = q is not None
        if calibrated:
            p50_rate = float(q["p50_rate"])
            slow_rate = float(q.get("p10_rate", p50_rate * 0.85))
            confidence = float(q.get("confidence", min(1.0, samples / 20.0)))
            punct_in_rate = bool(q.get("includes_punctuation_pauses", True))
        else:
            p50_rate = slow_rate = bootstrap_rate
            confidence = 0.0
            punct_in_rate = False

        if self.legacy_gate_consistent:
            legacy = self._legacy_rate_units(lang, d_key)
            if legacy is not None and p50_rate > legacy:
                self.diagnostics["rate_capped_by_legacy_gate"].append({"speaker": speaker_key, "delivery": d_key, "assumed_rate": round(p50_rate, 3), "legacy_gate_rate": round(legacy, 3)})
                notes.append("RATE_CAPPED_BY_LEGACY_GATE")
                p50_rate = legacy
                slow_rate = min(slow_rate, legacy)

        sentence_ends = len(_SENTENCE_END.findall(text))
        clause_breaks = len(_CLAUSE_BREAK.findall(text))
        pause_scale = voice.pause_scale
        punctuation_pause = 0.0 if punct_in_rate else (sentence_ends * pace.sentence_pause_sec + clause_breaks * pace.clause_pause_sec) * pause_scale
        delivery_pause = clause_breaks * mod.clause_pause_extra_sec * pause_scale
        explicit = max(0.0, float(explicit_pause_sec)) + max(0.0, float(nonverbal_sec))

        lexical_expected = units / max(p50_rate, 0.1)
        lexical_safe = units / max(slow_rate, 0.1)
        expected = lexical_expected + punctuation_pause + delivery_pause + explicit
        if calibrated:
            margin = CALIBRATED_MARGIN[voice.safety_profile.value] + mod.extra_margin * 0.5
            margin += (1.0 - confidence) * (BOOTSTRAP_MARGIN[voice.safety_profile.value] - CALIBRATED_MARGIN[voice.safety_profile.value])
        else:
            margin = BOOTSTRAP_MARGIN[voice.safety_profile.value] + mod.extra_margin
        safe = (lexical_safe + punctuation_pause + delivery_pause + explicit) * (1.0 + margin)
        return AdaptiveTurnEstimate(
            speaker_key=speaker_key, language=lang, delivery=d_key, units=units, unit_kind=pace.unit_kind, rate_units_per_sec=round(p50_rate, 4),
            rate_source="CALIBRATED" if calibrated else "BOOTSTRAP", lexical_sec=round(lexical_expected, 6), punctuation_pause_sec=round(punctuation_pause, 6),
            delivery_pause_sec=round(delivery_pause, 6), explicit_pause_sec=round(max(0.0, explicit_pause_sec), 6), nonverbal_sec=round(max(0.0, nonverbal_sec), 6),
            expected_duration_sec=round(expected, 6), safe_duration_sec=round(max(safe, expected), 6), margin_used=round(margin, 4), calibration_confidence=round(confidence, 3),
            calibration_samples=samples, notes=tuple(notes),
        )

    def estimate_turn(self, turn: Any, *, delivery: str | None = None, language: str | None = None) -> AdaptiveTurnEstimate:
        d = delivery or delivery_from_speech_rate(getattr(turn, "speech_rate", None))
        return self.estimate_text(str(turn.text), str(turn.speaker_key), delivery=d, language=language, explicit_pause_sec=float(getattr(turn, "explicit_pause_sec", 0.0) or 0.0))

    # -- packing support ------------------------------------------------------------
    def safe_seconds(self, text: str, speaker_key: str, delivery: str | None, language: str | None = None) -> float:
        return self.estimate_text(text, speaker_key, delivery=delivery, language=language).safe_duration_sec

    def max_tokens_fitting(self, tokens: Sequence[str], speaker_key: str, delivery: str | None, language: str, budget_sec: float) -> int:
        """Largest prefix length whose SAFE duration fits ``budget_sec`` (monotone => binary search)."""
        lo, hi = 0, len(tokens)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.safe_seconds(join_tokens(tokens[:mid], language), speaker_key, delivery, language) <= budget_sec + 1e-6:
                lo = mid
            else:
                hi = mid - 1
        return lo

    # -- assessment ---------------------------------------------------------------------
    def assess_segment(
        self,
        parts: Iterable[tuple[str, str, str | None]],
        *,
        effective_new_footage_sec: float,
        language: str | None = None,
        silent_head_sec: float = 0.0,
        silent_tail_sec: float = 0.0,
        has_camera_movement: bool = False,
        silent: bool = False,
    ) -> SegmentTimingAssessment:
        """parts = (text, speaker_key, delivery).  FEASIBILITY (hard) and UTILIZATION (soft) are separate."""
        items = list(parts)
        ests = [self.estimate_text(t, s, delivery=d, language=language) for t, s, d in items]
        handoffs = sum(1 for a, b in zip(items, items[1:], strict=False) if a[1] != b[1])
        available = compute_available_speech_seconds(
            effective_new_footage_sec, silent_head_sec=silent_head_sec, silent_tail_sec=silent_tail_sec, handoff_count=handoffs, has_turns=bool(items) and not silent,
            has_camera_movement=has_camera_movement)
        expected = sum(e.expected_duration_sec for e in ests)
        safe = sum(e.safe_duration_sec for e in ests)
        p50_ok, p90_ok = expected <= available + 1e-6, safe <= available + 1e-6
        if silent or not items:
            status = "FEASIBLE"
        elif p90_ok:
            status = "FEASIBLE"
        elif p50_ok:
            status = "SPLIT_REQUIRED"          # P50 fits, P90 does not => conservative split
        else:
            status = "SPLIT_REQUIRED" if len(items) > 1 or any(e.units > 1 for e in ests) else "REPLAN_REQUIRED"
        ratio, cls = classify_utilization(expected, available, silent=silent or not items)
        conf = min((e.calibration_confidence for e in ests), default=0.0)
        return SegmentTimingAssessment(round(available, 6), round(expected, 6), round(safe, 6), round(available - safe, 6), p50_ok, p90_ok, status, round(conf, 3),
                                       round(ratio, 4) if math.isfinite(ratio) else ratio, cls, handoffs)


__all__ = [
    "AdaptiveSpeechDurationModel", "AdaptiveTurnEstimate", "SegmentTimingAssessment", "DeliveryProfile", "DELIVERY_MODIFIERS", "VoicePaceProfile", "VoicePaceConfig",
    "SafetyProfile", "LANGUAGE_PACES", "detect_language", "count_units", "tokenize_for_split", "join_tokens", "alias_tokens_for_boundary", "coerce_delivery",
    "delivery_from_speech_rate", "classify_utilization", "MODEL_VERSION",
]
