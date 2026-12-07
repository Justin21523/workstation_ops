"""F8 — Application-owned audio output policy engine.

Sections 3, 5, 6, 7:
  - SpeechRenderPolicy with H3_NATIVE_SPEECH / H3_SILENT_GENERATIVE /
    DETERMINISTIC_SILENT_DELIVERY modes.
  - VAD+Whisper-backed silent speech classification.
  - Deterministic delivery-audio processor (silence/approved ambience only).
  - Bounded silent-retry policy.
  - Canonical safety rule: raw latent may NOT auto-become approved source
    if unexpected speech was detected and no validated silent-safe profile
    exists.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from h3_studio.domain.enums import (
    AudioOutputPolicy,
    SilentSpeechClassification,
)
from h3_studio.production.quality_contracts import QualityStatus

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Maximum bounded retry attempts for unexpected silent speech.
MAX_SILENT_RETRY_ATTEMPTS = 2

# Whisper word-recognition threshold.  Fewer than this many recognized words
# from a silent Clip does not block (may be noise/ambience).
SILENT_SPEECH_WORD_THRESHOLD = 2

# Silent-safe audio context — NOT yet proven; left as a capability gate.
# Only set to a real value if a controlled acceptance experiment passes.
SILENT_SAFE_AUDIO_CONTEXT: int | None = None  # None = feature disabled

_RECOGNIZABLE_RE = re.compile(r"\b[\w]{2,}\b")


# ---------------------------------------------------------------------------
# Silent speech classification
# ---------------------------------------------------------------------------


# F9 Section 9: calibrated from synthetic silence/tone/noise fixtures plus
# real H3 unexpected-speech transcripts (docs/LF2-R4T-F7-SILENT-AUDIO-ROOT-CAUSE.md)
# and Real-1/Real-2 acceptance renders. See
# docs/LF2-R4T-F9_STABILITY_ACCEPTANCE.md "Calibration evidence" for the
# measurements behind these numbers — do not change them without updating
# that evidence.
#
# Whisper's own ``no_speech_prob`` is a per-segment probability that the
# segment contains NO speech; ``avg_logprob`` is the model's average
# log-probability for the tokens it emitted (very negative = low
# confidence in its own transcription, i.e. more likely a hallucination
# over noise than a genuine transcription).
NO_SPEECH_PROB_CONFIDENT_SILENCE = 0.6  # >= this -> whisper itself thinks it's silence
AVG_LOGPROB_HALLUCINATION_FLOOR = -1.0  # <= this -> low-confidence transcription


def _segment_confidence_signals(
    segments: list[dict[str, Any]] | None,
) -> tuple[float | None, float | None]:
    """Return (mean no_speech_prob, mean avg_logprob) across segments with
    usable text, or (None, None) if no such signal is available (older
    evidence, or an adapter that doesn't provide it)."""
    if not segments:
        return None, None
    no_speech_values = [
        float(item["no_speech_prob"])
        for item in segments
        if isinstance(item, dict) and item.get("no_speech_prob") is not None
    ]
    logprob_values = [
        float(item["avg_logprob"])
        for item in segments
        if isinstance(item, dict) and item.get("avg_logprob") is not None
    ]
    mean_no_speech = sum(no_speech_values) / len(no_speech_values) if no_speech_values else None
    mean_logprob = sum(logprob_values) / len(logprob_values) if logprob_values else None
    return mean_no_speech, mean_logprob


def classify_silent_speech(
    observed_transcript: str,
    *,
    word_threshold: int = SILENT_SPEECH_WORD_THRESHOLD,
    segments: list[dict[str, Any]] | None = None,
) -> SilentSpeechClassification:
    """Classify Whisper output from a SILENT Clip using combined evidence.

    Text alone is insufficient — Whisper can hallucinate words on plain
    noise. When per-segment ``no_speech_prob``/``avg_logprob`` are available
    (``segments``, from ``qc/inference_runner._run_whisper``), they gate the
    text-based classification so a single low-confidence hallucinated word
    over wind noise does not block a Candidate. Only
    RECOGNIZABLE_UNEXPECTED_SPEECH is BLOCKING.
    """
    stripped = observed_transcript.strip()
    mean_no_speech, mean_logprob = _segment_confidence_signals(segments)

    words = _RECOGNIZABLE_RE.findall(stripped)
    if not stripped:
        return SilentSpeechClassification.NO_SPEECH
    if len(words) < word_threshold:
        # A single phoneme, fragment, or very low-confidence hit.
        return SilentSpeechClassification.WHISPER_LOW_CONFIDENCE
    if mean_logprob is not None and mean_logprob <= AVG_LOGPROB_HALLUCINATION_FLOOR:
        # Whisper produced enough text to pass the word threshold, but its
        # own confidence in that transcription is low — treat as a likely
        # ASR hallucination over noise/ambience, not a blocking detection.
        return SilentSpeechClassification.WHISPER_LOW_CONFIDENCE
    if mean_no_speech is not None and mean_no_speech >= NO_SPEECH_PROB_CONFIDENT_SILENCE:
        # A multi-word transcript and a high no_speech_prob disagree. That is
        # uncertain evidence, not proof of silence; keep the retry/human path
        # instead of allowing one Whisper threshold to create a clean PASS.
        return SilentSpeechClassification.WHISPER_LOW_CONFIDENCE

    # Naively determine whether the transcript is recognizable speech vs. noise.
    # Recognizable = mostly printable, alphabetic words.
    alpha_ratio = sum(1 for w in words if w.isalpha()) / max(len(words), 1)
    if alpha_ratio < 0.4:
        return SilentSpeechClassification.NOISE
    if alpha_ratio < 0.65:
        return SilentSpeechClassification.NON_SPEECH_VOCALIZATION
    return SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH


def silent_speech_qc_result(
    observed_transcript: str | None,
    *,
    word_threshold: int = SILENT_SPEECH_WORD_THRESHOLD,
    segments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a QC evidence dict for a SILENT Clip's audio output.

    This replaces the simple binary check in quality_contracts.silent_speech_result
    with the richer SilentSpeechClassification taxonomy.
    """
    if observed_transcript is None:
        return {
            "status": "NOT_EVALUATED",
            "code": "SPEECH_TRANSCRIPT_NOT_AVAILABLE",
            "classification": None,
        }
    classification = classify_silent_speech(
        observed_transcript, word_threshold=word_threshold, segments=segments
    )
    blocking = classification == SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH
    mean_no_speech, mean_logprob = _segment_confidence_signals(segments)
    recognized_word_count = len(_RECOGNIZABLE_RE.findall(observed_transcript))
    # A low-confidence transcript is not proof of intelligible speech, but a
    # multi-word transcript from a supposedly silent render is still material
    # evidence.  The former PASS incorrectly allowed Candidate 13's nine-word
    # gibberish transcript to look clean. Keep the classification honest while
    # routing it to human/retry review instead of claiming a confirmed speech
    # detection.
    suspicious_low_confidence = (
        classification == SilentSpeechClassification.WHISPER_LOW_CONFIDENCE
        and recognized_word_count >= word_threshold
    )
    return {
        "status": "BLOCKING" if blocking else "WARNING" if suspicious_low_confidence else "PASS",
        "code": (
            "UNEXPECTED_SPEECH_DETECTED"
            if blocking
            else "SUSPICIOUS_UNEXPECTED_SPEECH_LOW_CONFIDENCE"
            if suspicious_low_confidence
            else None
        ),
        "classification": classification.value,
        "observed_transcript": observed_transcript,
        "mean_no_speech_prob": mean_no_speech,
        "mean_avg_logprob": mean_logprob,
        "recognized_word_count": recognized_word_count,
        "automatic_decision_eligibility": (
            "RETRY_QC" if suspicious_low_confidence else "HOLD_FOR_HUMAN" if blocking else None
        ),
    }


# ---------------------------------------------------------------------------
# Deterministic audio-signal measurement (LF2-R4T-F15-G-P2.2 Part M)
#
# ASR (Whisper) is the wrong tool to prove a deterministically-muted
# artifact is silent -- it reliably hallucinates a short generic phrase
# ("Thank you.") on digital silence rather than an empty transcript. This
# section adds a decoded-signal check (ffprobe/ffmpeg -- both already a
# hard dependency of this module) as the PRIMARY authority for whether an
# artifact contains any meaningful audible signal at all. ASR remains
# meaningful only when this check says a signal is actually present.
#
# Two questions, kept explicitly separate:
#   Question A (deterministic, signal-based): does the artifact contain
#     meaningful audible signal at all? Answered here.
#   Question B (ASR-based, only meaningful when A says signal is present):
#     if signal exists, is it intelligible speech? Answered by
#     classify_silent_speech/silent_speech_qc_result above -- reused, not
#     duplicated.
#
# Thresholds are defined generically from the delivery encoding path plus
# synthetic known-silent/known-non-silent fixtures (see
# tests/test_lf2_r4t_f15g2_2_audio_signal.py) -- NOT tuned against real H3
# evidence. Record AUDIO_SIGNAL_POLICY_VERSION in every evidence record so
# a future threshold change is traceable.
# ---------------------------------------------------------------------------

AUDIO_SIGNAL_POLICY_VERSION = "f15g2-2-signal-v1"

# ffmpeg's volumedetect filter reports mean_volume (RMS-ish, dBFS) and
# max_volume (peak, dBFS) relative to full scale. A stream that never
# exceeds these floors is treated as containing no meaningful audible
# signal. Proven against a real ffmpeg-generated silent fixture (reports
# near the digital noise floor, well below these) and a real generated
# 440Hz tone fixture (reports near 0 dBFS, well above these) before this
# module is trusted against any real H3 evidence.
PEAK_THRESHOLD_DBFS = -60.0
RMS_THRESHOLD_DBFS = -70.0

# A stream shorter than this is not long enough for volumedetect's
# aggregate stats to be meaningful; treat it as SILENT rather than assert
# a signal verdict from noise.
MIN_SIGNAL_DURATION_SEC = 0.05

_VOLUMEDETECT_MEAN_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
_VOLUMEDETECT_MAX_RE = re.compile(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")


@dataclass(frozen=True)
class AudioSignalMeasurement:
    """Raw decoded-signal measurement for one video's audio track."""

    audio_stream_present: bool
    duration_sec: float | None
    peak_dbfs: float | None
    rms_dbfs: float | None


@dataclass(frozen=True)
class AudioSignalVerdict:
    """PRODUCT_AUDIO_SIGNAL verdict (SILENT / SIGNAL_PRESENT) plus the
    measurement and policy version that produced it -- always persisted
    together so a verdict is never reported without its evidence."""

    audio_signal_policy_version: str
    audio_stream_present: bool
    signal: str  # "SILENT" | "SIGNAL_PRESENT"
    peak_dbfs: float | None
    rms_dbfs: float | None
    duration_sec: float | None
    peak_threshold_dbfs: float
    rms_threshold_dbfs: float
    min_signal_duration_sec: float


def _ffprobe_has_audio_stream(video_path: Path, *, timeout: int) -> bool:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=index", "-of", "csv=p=0",
            str(video_path),
        ],
        capture_output=True, text=True, timeout=timeout, check=False,
    )
    return bool(result.stdout.strip())


def _ffprobe_audio_duration(video_path: Path, *, timeout: int) -> float | None:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=duration", "-of", "csv=p=0",
            str(video_path),
        ],
        capture_output=True, text=True, timeout=timeout, check=False,
    )
    text = result.stdout.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _ffmpeg_volumedetect(video_path: Path, *, timeout: int) -> tuple[float | None, float | None]:
    """Return (peak_dbfs, rms_dbfs) via ffmpeg's volumedetect filter."""
    result = subprocess.run(
        [
            "ffmpeg", "-i", str(video_path),
            "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=timeout, check=False,
    )
    stderr = result.stderr
    mean_match = _VOLUMEDETECT_MEAN_RE.search(stderr)
    max_match = _VOLUMEDETECT_MAX_RE.search(stderr)
    rms_dbfs = float(mean_match.group(1)) if mean_match else None
    peak_dbfs = float(max_match.group(1)) if max_match else None
    return peak_dbfs, rms_dbfs


def measure_audio_signal(video_path: Path, *, timeout: int = 60) -> AudioSignalMeasurement:
    """Decode-level measurement of a video's audio track. No ASR involved."""
    audio_stream_present = _ffprobe_has_audio_stream(video_path, timeout=timeout)
    if not audio_stream_present:
        return AudioSignalMeasurement(
            audio_stream_present=False, duration_sec=None, peak_dbfs=None, rms_dbfs=None,
        )
    duration_sec = _ffprobe_audio_duration(video_path, timeout=timeout)
    peak_dbfs, rms_dbfs = _ffmpeg_volumedetect(video_path, timeout=timeout)
    return AudioSignalMeasurement(
        audio_stream_present=True,
        duration_sec=duration_sec,
        peak_dbfs=peak_dbfs,
        rms_dbfs=rms_dbfs,
    )


def classify_audio_signal(
    measurement: AudioSignalMeasurement,
    *,
    peak_threshold_dbfs: float = PEAK_THRESHOLD_DBFS,
    rms_threshold_dbfs: float = RMS_THRESHOLD_DBFS,
    min_signal_duration_sec: float = MIN_SIGNAL_DURATION_SEC,
) -> AudioSignalVerdict:
    """Derive Question A's SILENT/SIGNAL_PRESENT verdict from a measurement.

    Never asserts SILENT merely because a measurement could not be taken
    (e.g. volumedetect produced no parseable output) -- that case routes to
    SIGNAL_PRESENT so it is escalated to ASR/human review instead of
    silently passing as an unproven PASS.
    """
    if not measurement.audio_stream_present or (
        measurement.duration_sec is not None
        and measurement.duration_sec < min_signal_duration_sec
    ):
        signal = "SILENT"
    elif measurement.peak_dbfs is None or measurement.rms_dbfs is None:
        signal = "SIGNAL_PRESENT"
    elif (
        measurement.peak_dbfs <= peak_threshold_dbfs
        and measurement.rms_dbfs <= rms_threshold_dbfs
    ):
        signal = "SILENT"
    else:
        signal = "SIGNAL_PRESENT"

    return AudioSignalVerdict(
        audio_signal_policy_version=AUDIO_SIGNAL_POLICY_VERSION,
        audio_stream_present=measurement.audio_stream_present,
        signal=signal,
        peak_dbfs=measurement.peak_dbfs,
        rms_dbfs=measurement.rms_dbfs,
        duration_sec=measurement.duration_sec,
        peak_threshold_dbfs=peak_threshold_dbfs,
        rms_threshold_dbfs=rms_threshold_dbfs,
        min_signal_duration_sec=min_signal_duration_sec,
    )


def evaluate_product_silence(
    delivery_video_path: Path,
    *,
    asr_transcript: str | None = None,
    asr_segments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """PRODUCT_SILENCE authority: the decoded signal, never overridden by an
    ASR hallucination on that same silent signal.

    When the signal check says SILENT: PRODUCT_SILENCE = PASS,
    ASR_APPLICABILITY = NOT_APPLICABLE, regardless of what Whisper
    produced. A supplied transcript is preserved as forensic evidence
    (ASR_ON_SILENCE = UNRELIABLE), never deleted, never allowed to
    downgrade the verdict.

    When the signal check says SIGNAL_PRESENT: ASR becomes the relevant
    question, using the SAME classify_silent_speech/silent_speech_qc_result
    classifier already used for raw evidence -- not a second classifier.
    """
    measurement = measure_audio_signal(delivery_video_path)
    verdict = classify_audio_signal(measurement)

    evidence: dict[str, Any] = {
        "audio_signal_policy_version": verdict.audio_signal_policy_version,
        "product_audio_stream_present": verdict.audio_stream_present,
        "product_audio_signal": verdict.signal,
        "product_signal_peak_dbfs": verdict.peak_dbfs,
        "product_signal_rms_dbfs": verdict.rms_dbfs,
        "product_signal_duration_sec": verdict.duration_sec,
        "peak_threshold_dbfs": verdict.peak_threshold_dbfs,
        "rms_threshold_dbfs": verdict.rms_threshold_dbfs,
    }

    if verdict.signal == "SILENT":
        evidence["asr_applicability"] = "NOT_APPLICABLE"
        evidence["status"] = "PASS"
        evidence["product_silence"] = "PASS"
        evidence["product_speech_safety"] = "PASS"
        # Preserve the typed silent outcome for the canonical-safety gate even
        # when Whisper emitted a hallucinated transcript.  The raw transcript
        # remains forensic evidence below; it is never rewritten or discarded.
        evidence["classification"] = SilentSpeechClassification.NO_SPEECH.value
        if asr_transcript is not None:
            evidence["asr_on_silence"] = "UNRELIABLE"
            evidence["asr_on_silence_transcript"] = asr_transcript
        return evidence

    evidence["asr_applicability"] = "APPLICABLE"
    if asr_transcript is None:
        evidence["product_silence"] = "NOT_EVALUATED"
        evidence["product_speech_safety"] = "NOT_EVALUATED"
        evidence["code"] = "SIGNAL_PRESENT_ASR_NOT_RUN"
        return evidence

    asr_qc = silent_speech_qc_result(asr_transcript, segments=asr_segments)
    evidence["product_silence"] = asr_qc["status"]
    evidence["product_speech_safety"] = "FAIL" if asr_qc["status"] == "BLOCKING" else "PASS"
    evidence["asr_qc"] = asr_qc
    evidence["classification"] = asr_qc.get("classification")
    evidence["status"] = asr_qc["status"]
    evidence["observed_transcript"] = asr_transcript
    return evidence


def evaluate_raw_audio_epistemic(
    raw_video_path: Path,
    *,
    asr_transcript: str | None,
    asr_segments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Epistemic-care evidence for RAW H3 audio (binding correction: raw
    audio signal must never be assumed present just because it's raw H3
    output). Reuses classify_silent_speech -- does not build a second
    classifier for raw evidence.

    Signal absent -> no audible speech regardless of any ASR transcript.
    Signal present -> the existing classifier resolves whether the
    transcript is confident speech, ambiguous (-> HUMAN_REVIEW_REQUIRED),
    or noise/non-speech.

    F15-G Audio Authority: signal present + an EMPTY ASR transcript is
    NOT proof of silence -- it only proves Whisper returned no text. A
    real Q5 near-miss showed genuine audible garbled speech-like content
    (peak -11.1 dBFS, well above the silence floor) that a human heard
    clearly while Whisper transcribed nothing. This must never resolve to
    a safe-sounding classification; it resolves to
    SPEECH_SAFETY_UNRESOLVED, forcing human review / blocking downstream
    continuation-authority use rather than silently passing.
    """
    measurement = measure_audio_signal(raw_video_path)
    verdict = classify_audio_signal(measurement)
    mean_no_speech, mean_logprob = _segment_confidence_signals(asr_segments)

    classification: str
    if verdict.signal != "SIGNAL_PRESENT":
        classification = "NO_AUDIBLE_SPEECH_NO_SIGNAL"
    elif asr_transcript is None:
        classification = "SIGNAL_PRESENT_ASR_NOT_RUN"
    else:
        silent_cls = classify_silent_speech(asr_transcript, segments=asr_segments)
        if silent_cls == SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH:
            classification = "RECOGNIZABLE_UNEXPECTED_SPEECH"
        elif silent_cls == SilentSpeechClassification.WHISPER_LOW_CONFIDENCE:
            classification = "HUMAN_REVIEW_REQUIRED"
        elif silent_cls == SilentSpeechClassification.NOISE:
            classification = "SIGNAL_PRESENT_NOISE_NOT_SPEECH"
        elif silent_cls == SilentSpeechClassification.NON_SPEECH_VOCALIZATION:
            classification = "NON_SPEECH_VOCALIZATION"
        elif silent_cls == SilentSpeechClassification.NO_SPEECH:
            # Signal is present but ASR returned an empty transcript --
            # this is NOT evidence of safety.  Fail closed: unresolved,
            # never a silent/safe-sounding label.
            classification = "SPEECH_SAFETY_UNRESOLVED"
        else:
            # No other SilentSpeechClassification member is ever returned
            # by classify_silent_speech today; fail closed rather than
            # assume safety for any future/unexpected value.
            classification = "SPEECH_SAFETY_UNRESOLVED"

    return {
        "audio_signal_policy_version": verdict.audio_signal_policy_version,
        "raw_audio_stream_present": verdict.audio_stream_present,
        "raw_audio_signal_present": verdict.signal == "SIGNAL_PRESENT",
        "raw_signal_peak_dbfs": verdict.peak_dbfs,
        "raw_signal_rms_dbfs": verdict.rms_dbfs,
        "raw_asr_transcript": asr_transcript,
        "raw_asr_confidence": {
            "mean_no_speech_prob": mean_no_speech,
            "mean_avg_logprob": mean_logprob,
        },
        "raw_audible_speech_technical_classification": classification,
    }


# ---------------------------------------------------------------------------
# Delivery-audio processor
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeliveryAudioResult:
    """Result of applying DETERMINISTIC_SILENT_DELIVERY to a Clip."""

    raw_video_path: str
    raw_video_sha256: str
    delivery_video_path: str
    delivery_video_sha256: str
    delivery_audio_path: str | None
    delivery_audio_sha256: str | None
    audio_policy: AudioOutputPolicy
    processing_version: str = "f8-silent-delivery-v1"
    notes: str = ""


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def apply_deterministic_silent_delivery(
    raw_video_path: Path,
    output_dir: Path,
    *,
    candidate_id: str,
    approved_ambience_path: Path | None = None,
) -> DeliveryAudioResult:
    """Strip or replace audio for DETERMINISTIC_SILENT_DELIVERY.

    The raw H3 artifact is NEVER modified.  A new delivery file is created
    in ``output_dir``.  The caller is responsible for persisting provenance.

    ``approved_ambience_path`` may supply an explicitly authorized non-speech
    ambience file.  If None, the delivery audio is pure silence.

    Do NOT invent a new ambience asset; only use one explicitly authorized.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    delivery_path = output_dir / f"delivery_{candidate_id}.mp4"

    raw_sha = _sha256_path(raw_video_path)

    if approved_ambience_path is not None and approved_ambience_path.is_file():
        # Replace audio with approved non-speech ambience.
        cmd = [
            "ffmpeg", "-y",
            "-i", str(raw_video_path),
            "-i", str(approved_ambience_path),
            "-c:v", "copy",
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-shortest",
            str(delivery_path),
        ]
        notes = f"audio replaced with approved ambience: {approved_ambience_path.name}"
    else:
        # Replace audio with silence. LF2-R4T-F15-G: "aeval=0" left the
        # output stream's channel layout unset on this system's ffmpeg
        # build, which the native AAC encoder then refused to encode
        # ("Unsupported channel layout") -- reproduced directly against
        # the real ffmpeg binary this function calls, for both mono and
        # stereo sources. "volume=0" silences audio the same way while
        # preserving the source channel layout/count exactly, and encodes
        # cleanly for both.
        cmd = [
            "ffmpeg", "-y",
            "-i", str(raw_video_path),
            "-af", "volume=0",
            "-c:v", "copy",
            str(delivery_path),
        ]
        notes = "audio replaced with deterministic silence"

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"DETERMINISTIC_SILENT_DELIVERY ffmpeg failed: {result.stderr[:500]}"
        )

    delivery_sha = _sha256_path(delivery_path)
    return DeliveryAudioResult(
        raw_video_path=str(raw_video_path),
        raw_video_sha256=raw_sha,
        delivery_video_path=str(delivery_path),
        delivery_video_sha256=delivery_sha,
        delivery_audio_path=str(delivery_path),
        delivery_audio_sha256=delivery_sha,
        audio_policy=AudioOutputPolicy.DETERMINISTIC_SILENT_DELIVERY,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Silent retry policy
# ---------------------------------------------------------------------------


@dataclass
class SilentRetryState:
    """Bounded retry state for unexpected speech in SILENT Clips.

    This is an application-owned policy object, not persisted directly.
    The caller is responsible for reading attempt counts from the Candidate
    history and initializing this object accordingly.
    """

    attempt: int = 1
    max_attempts: int = MAX_SILENT_RETRY_ATTEMPTS
    used_speaker_fix: bool = False
    attempts_log: list[dict[str, Any]] = field(default_factory=list)

    @property
    def budget_exhausted(self) -> bool:
        return self.attempt > self.max_attempts

    def next_retry_action(
        self,
        *,
        audio_carryover_suspected: bool = False,
        speaker_fix_eligible: bool = False,
    ) -> dict[str, Any]:
        """Return the next deterministic retry action or BLOCKED decision.

        Rules (matches the validated LF2-R4T-F7 silent-audio recovery
        contract: the FIRST observed silent-speech failure on a CONTINUE
        Candidate may already request the validated SPEAKER_FIX_5CTX
        profile, used at most once per Candidate lineage)
        -----
        Any attempt within budget → SPEAKER_FIX_5CTX if
        audio_carryover_suspected and eligible and not already used;
        otherwise new seed (REROLL).
        After max → BLOCKED, require human review.
        """
        if self.budget_exhausted:
            return {
                "action": "BLOCKED",
                "reason": "SILENT_RETRY_BUDGET_EXHAUSTED",
                "attempt": self.attempt,
                "max_attempts": self.max_attempts,
            }

        if (
            audio_carryover_suspected
            and speaker_fix_eligible
            and not self.used_speaker_fix
        ):
            self.used_speaker_fix = True
            return {
                "action": "SPEAKER_FIX_5CTX",
                "attempt": self.attempt,
                "reason": "AUDIO_CARRYOVER_SUSPECTED",
            }

        return {
            "action": "REROLL",
            "attempt": self.attempt,
            "reason": "UNEXPECTED_SPEECH_REROLL",
        }

    def record_attempt(self, result: dict[str, Any]) -> None:
        self.attempts_log.append({"attempt": self.attempt, **result})
        self.attempt += 1


# ---------------------------------------------------------------------------
# Canonical safety rule
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CanonicalLatentSafetyDecision:
    """Whether a raw H3 latent is safe to use as canonical continuation.

    If raw H3 audio has RECOGNIZABLE_UNEXPECTED_SPEECH and no validated
    silent-safe continuation profile exists, the latent may NOT automatically
    become the canonical continuation source.
    """

    safe: bool
    reason: str
    blocking_code: str | None = None
    requires_human_override: bool = False
    silent_safe_profile_available: bool = False
    # F15-G2 Q7 resumption: distinct from the old, never-implemented
    # ``silent_safe_profile_available``/``SILENT_SAFE_AUDIO_CONTEXT`` gate.
    # When the raw latent carries unsafe/unresolved speech but the
    # empirically-qualified VIDEO_ONLY_AUDIO_RESET mechanism is available,
    # approval may proceed *restricted*: the candidate becomes canonical
    # (its VIDEO is trustworthy) but its RAW AUDIO must never be consumed by
    # a future continuation -- only VIDEO_ONLY_AUDIO_RESET may use it as a
    # source. Callers must persist these two fields as evidence on the
    # candidate and enforce them at continuation-source resolution time.
    raw_audio_continuation_authority: str = "UNRESTRICTED"
    required_continuation_context_strategy: str | None = None

    @property
    def qc_status(self) -> QualityStatus:
        if not self.safe:
            return "BLOCKING"
        return "PASS"


def evaluate_silent_canonical_safety(
    *,
    speech_classification: SilentSpeechClassification,
    qc_status: str | None = None,
    silent_safe_profile_available: bool = False,
    human_override: bool = False,
    video_only_reset_supported: bool = False,
) -> CanonicalLatentSafetyDecision:
    """Apply the canonical latent safety rule for SILENT Clips.

    Making the DELIVERY artifact silent does not prove the RAW continuation
    latent is speech-clean.  Therefore:

    - If RECOGNIZABLE_UNEXPECTED_SPEECH, or the QC evidence is WARNING
      (e.g. WHISPER_LOW_CONFIDENCE with a suspicious multi-word transcript
      -- ``silent_speech_qc_result`` deliberately does not mark this a clean
      PASS, only routes it to human/retry review; it is unresolved, not
      proven safe) and no validated silent-safe profile and
      VIDEO_ONLY_AUDIO_RESET is not available:
      → BLOCK approval (or require explicit human override with WARNING).
    - If unsafe/unresolved but silent-safe profile available:
      → PASS with silent-safe profile context noted.
    - If unsafe/unresolved, no silent-safe profile, but
      VIDEO_ONLY_AUDIO_RESET is available: → PASS *restricted* -- the
      candidate's VIDEO is trustworthy and may become canonical, but its
      RAW AUDIO is never authorized for continuation; only
      VIDEO_ONLY_AUDIO_RESET may consume it downstream.
    - Otherwise → PASS.
    """
    requires_restriction = (
        speech_classification == SilentSpeechClassification.RECOGNIZABLE_UNEXPECTED_SPEECH
        or qc_status == "WARNING"
    )
    if not requires_restriction:
        return CanonicalLatentSafetyDecision(
            safe=True,
            reason="NO_UNEXPECTED_SPEECH_DETECTED",
            silent_safe_profile_available=silent_safe_profile_available,
        )

    if human_override:
        return CanonicalLatentSafetyDecision(
            safe=True,
            reason="HUMAN_OVERRIDE_ACCEPTED",
            requires_human_override=False,
            silent_safe_profile_available=silent_safe_profile_available,
        )

    if silent_safe_profile_available:
        return CanonicalLatentSafetyDecision(
            safe=True,
            reason="SILENT_SAFE_PROFILE_MITIGATES_LATENT",
            silent_safe_profile_available=True,
        )

    if video_only_reset_supported:
        return CanonicalLatentSafetyDecision(
            safe=True,
            reason="VIDEO_ONLY_AUDIO_RESET_RESTRICTED_APPROVAL",
            silent_safe_profile_available=False,
            raw_audio_continuation_authority="FORBIDDEN",
            required_continuation_context_strategy="VIDEO_ONLY_AUDIO_RESET",
        )

    # No validated profile, no video-only-reset mechanism available: block.
    return CanonicalLatentSafetyDecision(
        safe=False,
        reason="UNEXPECTED_SPEECH_IN_RAW_LATENT_NO_SAFE_PROFILE",
        blocking_code="SILENT_CANONICAL_SAFETY_BLOCKED",
        requires_human_override=True,
        silent_safe_profile_available=False,
    )


# ---------------------------------------------------------------------------
# SpeechProvider stub (Section 9)
# ---------------------------------------------------------------------------


class SpeechProviderCapability:
    """Read-only capability report for local speech synthesis tools.

    F8 Section 9 — READ-ONLY audit result for XTTS v2 + RVC.

    Findings:
      TTS (XTTS v2) version 0.22.0 is installed at system level.
      Torch 2.9.1+cu130, torchaudio 2.9.1+cu130 are present.
      XTTS v2 model: /mnt/c/ai_models/audio/tts/
                     tts_models--multilingual--multi-dataset--xtts_v2/model.pth
      Sample rate: 22050 Hz.
      Supported languages include English.
      ECAPA VoxCeleb speaker embeddings are present but speechbrain is NOT
      installed in the current environment.
      RVC pre-trained models (hubert_base.pt, rmvpe.pt) are present but
      no RVC inference environment was found.
      pyannote cache: NOT found.

    Verdict:
      XTTS v2 *could* produce deterministic TTS text→WAV using the existing
      system Python environment (TTS 0.22.0 is importable), but:
        1. Voice conversion (RVC) would require a separate environment.
        2. Speaker identity via ECAPA requires speechbrain (not installed).
        3. Integration has not been validated in the production venv.
        4. A full voice-cloning pipeline (text → TTS → RVC → WAV) has
           NOT been acceptance-tested.

      Therefore: EXTERNAL_EXACT_AUDIO = UNSUPPORTED for this milestone.

    This class is deliberately not instantiated automatically.  It serves as
    documentation and a future hook for capability-gated activation.
    """

    EXTERNAL_EXACT_AUDIO_SUPPORTED = False
    XTTS_V2_INSTALLED = True
    XTTS_V2_VERSION = "0.22.0"
    XTTS_V2_MODEL_PATH = (
        "/mnt/c/ai_models/audio/tts/"
        "tts_models--multilingual--multi-dataset--xtts_v2/model.pth"
    )
    XTTS_V2_SAMPLE_RATE = 22050
    RVC_PRETRAINED_AVAILABLE = True
    ECAPA_AVAILABLE = True
    SPEECHBRAIN_INSTALLED = False
    PYANNOTE_CACHE_FOUND = False

    @classmethod
    def report(cls) -> dict[str, Any]:
        return {
            "schema_version": "f8-speech-provider-audit-v1",
            "external_exact_audio_supported": cls.EXTERNAL_EXACT_AUDIO_SUPPORTED,
            "xtts_v2": {
                "installed": cls.XTTS_V2_INSTALLED,
                "version": cls.XTTS_V2_VERSION,
                "model_path": cls.XTTS_V2_MODEL_PATH,
                "sample_rate": cls.XTTS_V2_SAMPLE_RATE,
                "voice_cloning_capable": True,
                "languages": ["en", "es", "fr", "de"],
                "production_validated": False,
            },
            "rvc": {
                "pretrained_available": cls.RVC_PRETRAINED_AVAILABLE,
                "inference_env_found": False,
                "production_validated": False,
            },
            "ecapa": {
                "checkpoint_available": cls.ECAPA_AVAILABLE,
                "speechbrain_installed": cls.SPEECHBRAIN_INSTALLED,
                "production_validated": False,
            },
            "pyannote": {
                "cache_found": cls.PYANNOTE_CACHE_FOUND,
            },
            "verdict": (
                "UNSUPPORTED: XTTS v2 is importable but a full validated pipeline "
                "(text→TTS→optional RVC→WAV) has not been acceptance-tested in this "
                "production environment.  Do not enable EXTERNAL_EXACT_AUDIO without "
                "explicit validated acceptance."
            ),
        }
