"""Speech-rate calibration seam (Batch K).

Batch K does not yet have trustworthy real ASR/timing evidence -- that
arrives with Batch L's QC engine.  Rather than adding persistence ahead of
real evidence, this module defines the *provider abstraction* plus a
bootstrap default and an in-memory EMA implementation used only by tests to
prove the blending math.  No database table is introduced here.

When Batch L supplies real per-Clip ASR-measured speech duration, a durable
provider implementation can be added behind this same protocol without
touching any call site in ``speech_contract.py``/``quality_contracts.py``.
"""

from __future__ import annotations

from typing import Protocol

from h3_studio.production.speech_contract import DEFAULT_TIMING_PROFILES

# One clip's worth of evidence cannot be trusted to move a speaker's
# calibrated rate very far, and a speaker needs a minimum number of
# observations before calibration is trusted over the static bootstrap
# profile at all.
DEFAULT_EMA_ALPHA = 0.2
MIN_SAMPLES_BEFORE_TRUSTED = 3
MIN_PLAUSIBLE_WPS = 1.0
MAX_PLAUSIBLE_WPS = 6.0


class SpeechRateCalibrationProvider(Protocol):
    """Resolves an empirically-calibrated speech rate for one speaker/delivery.

    Returns ``None`` when no calibration exists or the sample count is below
    the trust threshold -- callers must fall back to the static bootstrap
    profile (``DEFAULT_TIMING_PROFILES``) in that case.
    """

    def resolve_rate(
        self, speaker_key: str, delivery: str | None, language: str
    ) -> float | None:
        ...

    def sample_count(self, speaker_key: str, delivery: str | None, language: str) -> int:
        ...


class BootstrapCalibrationProvider:
    """The real-world default: no calibration store, always defers to the
    static bootstrap profile.  This is the provider used in production today
    -- 'insufficient calibration fallback' is the common path until Batch L
    supplies real evidence.
    """

    def resolve_rate(
        self, speaker_key: str, delivery: str | None, language: str
    ) -> float | None:
        return None

    def sample_count(self, speaker_key: str, delivery: str | None, language: str) -> int:
        return 0


class InMemoryEMACalibrationProvider:
    """Test-only EMA calibration store.

    ``observe()`` blends a new observed rate into the running estimate with a
    bounded weight (``alpha``) so a single abnormal Clip cannot dominate the
    speaker's profile, and clamps the result to a plausible wps range.
    """

    def __init__(self, *, alpha: float = DEFAULT_EMA_ALPHA) -> None:
        self._alpha = max(0.01, min(alpha, 0.9))
        self._rates: dict[tuple[str, str | None, str], float] = {}
        self._counts: dict[tuple[str, str | None, str], int] = {}

    def observe(
        self,
        speaker_key: str,
        delivery: str | None,
        language: str,
        observed_wps: float,
    ) -> None:
        key = (speaker_key, delivery, language)
        clamped = max(MIN_PLAUSIBLE_WPS, min(float(observed_wps), MAX_PLAUSIBLE_WPS))
        previous = self._rates.get(key)
        self._rates[key] = clamped if previous is None else (
            previous * (1.0 - self._alpha) + clamped * self._alpha
        )
        self._counts[key] = self._counts.get(key, 0) + 1

    def resolve_rate(
        self, speaker_key: str, delivery: str | None, language: str
    ) -> float | None:
        key = (speaker_key, delivery, language)
        if self._counts.get(key, 0) < MIN_SAMPLES_BEFORE_TRUSTED:
            return None
        return self._rates.get(key)

    def sample_count(self, speaker_key: str, delivery: str | None, language: str) -> int:
        return self._counts.get((speaker_key, delivery, language), 0)


def resolve_effective_speech_rate(
    speaker_key: str,
    delivery: str | None,
    *,
    language: str = "English",
    provider: SpeechRateCalibrationProvider | None = None,
    profiles: dict[str, dict[str, float]] | None = None,
    fallback_rate: float | None = None,
) -> tuple[float, int]:
    """Resolve the effective wps for one speaker, falling back to the
    static bootstrap profile whenever no trusted calibration exists.

    Returns ``(rate_wps, sample_count)`` -- ``sample_count`` is surfaced for
    telemetry (``speaker_calibration_sample_count``), independent of whether
    the calibrated value was actually used.
    """

    active_provider = provider or BootstrapCalibrationProvider()
    calibrated = active_provider.resolve_rate(speaker_key, delivery, language)
    samples = active_provider.sample_count(speaker_key, delivery, language)
    if calibrated is not None:
        return calibrated, samples
    if fallback_rate is not None:
        return fallback_rate, samples
    profile = (profiles or DEFAULT_TIMING_PROFILES).get(
        language, DEFAULT_TIMING_PROFILES.get("English", {"normal_wps": 2.65})
    )
    return float(profile.get("normal_wps", 2.65)), samples
