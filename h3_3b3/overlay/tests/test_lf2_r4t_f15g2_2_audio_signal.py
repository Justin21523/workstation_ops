"""LF2-R4T-F15-G-P2.2 Part M -- deterministic audio-signal silence check.

ASR (Whisper) is the wrong tool to prove a deterministically-muted
artifact is silent -- it hallucinates a short generic phrase on digital
silence rather than an empty transcript (see
docs/LF2-R4T-F15-G-P2-PRODUCT-SAFE-SILENCE-EVIDENCE.md). These tests prove
the new decoded-signal check (audio_policy.measure_audio_signal /
classify_audio_signal / evaluate_product_silence / evaluate_raw_audio_epistemic)
against real ffmpeg-generated fixtures in BOTH directions -- a real silent
file and a real tone file -- before it is trusted against any real H3
evidence. Thresholds are not tuned against real H3 videos here.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from h3_studio.production.audio_policy import (
    classify_audio_signal,
    evaluate_product_silence,
    evaluate_raw_audio_epistemic,
    measure_audio_signal,
)


def _make_silent_video(path: Path) -> None:
    """Real video with a genuinely silent (digital-zero) audio track."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=1",
            "-c:v", "libx264", "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def _make_tone_video(path: Path) -> None:
    """Real video with an audible 440Hz sine-wave tone."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def _make_no_audio_video(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
            "-c:v", "libx264",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def test_measure_and_classify_real_silent_fixture(tmp_path: Path) -> None:
    video = tmp_path / "silent.mp4"
    _make_silent_video(video)

    measurement = measure_audio_signal(video)
    assert measurement.audio_stream_present is True
    verdict = classify_audio_signal(measurement)

    assert verdict.signal == "SILENT"
    assert verdict.peak_dbfs is not None
    assert verdict.rms_dbfs is not None


def test_measure_and_classify_real_tone_fixture(tmp_path: Path) -> None:
    video = tmp_path / "tone.mp4"
    _make_tone_video(video)

    measurement = measure_audio_signal(video)
    assert measurement.audio_stream_present is True
    verdict = classify_audio_signal(measurement)

    assert verdict.signal == "SIGNAL_PRESENT"
    assert verdict.peak_dbfs is not None and verdict.peak_dbfs > -30.0


def test_no_audio_stream_classifies_silent(tmp_path: Path) -> None:
    video = tmp_path / "no_audio.mp4"
    _make_no_audio_video(video)

    measurement = measure_audio_signal(video)
    assert measurement.audio_stream_present is False
    verdict = classify_audio_signal(measurement)
    assert verdict.signal == "SILENT"


def test_evaluate_product_silence_on_silent_fixture_ignores_asr_hallucination(
    tmp_path: Path,
) -> None:
    """Core Part M fix: a Whisper hallucination ("Thank you.") on a real
    silent fixture must NOT downgrade PRODUCT_SILENCE from PASS -- the
    decoded signal is the authority, not the transcript."""
    video = tmp_path / "silent.mp4"
    _make_silent_video(video)

    evidence = evaluate_product_silence(
        video,
        asr_transcript="Thank you.",
        asr_segments=[
            {"text": "Thank you.", "no_speech_prob": 0.816, "avg_logprob": -0.256},
        ],
    )

    assert evidence["product_audio_signal"] == "SILENT"
    assert evidence["asr_applicability"] == "NOT_APPLICABLE"
    assert evidence["product_silence"] == "PASS"
    assert evidence["product_speech_safety"] == "PASS"
    # Forensic evidence preserved, not deleted.
    assert evidence["asr_on_silence"] == "UNRELIABLE"
    assert evidence["asr_on_silence_transcript"] == "Thank you."


def test_evaluate_product_silence_on_tone_fixture_routes_to_asr(tmp_path: Path) -> None:
    video = tmp_path / "tone.mp4"
    _make_tone_video(video)

    evidence = evaluate_product_silence(
        video,
        asr_transcript="Can you hear this clearly right now",
        asr_segments=[
            {
                "text": "Can you hear this clearly right now",
                "no_speech_prob": 0.05,
                "avg_logprob": -0.1,
            }
        ],
    )

    assert evidence["product_audio_signal"] == "SIGNAL_PRESENT"
    assert evidence["asr_applicability"] == "APPLICABLE"
    assert evidence["product_silence"] == "BLOCKING"
    assert evidence["product_speech_safety"] == "FAIL"


def test_evaluate_raw_audio_epistemic_no_signal_never_asserts_speech(tmp_path: Path) -> None:
    video = tmp_path / "silent.mp4"
    _make_silent_video(video)

    evidence = evaluate_raw_audio_epistemic(
        video, asr_transcript="Thank you.", asr_segments=None,
    )

    assert evidence["raw_audio_signal_present"] is False
    assert (
        evidence["raw_audible_speech_technical_classification"]
        == "NO_AUDIBLE_SPEECH_NO_SIGNAL"
    )


def test_evaluate_raw_audio_epistemic_signal_present_confident_speech(tmp_path: Path) -> None:
    video = tmp_path / "tone.mp4"
    _make_tone_video(video)

    evidence = evaluate_raw_audio_epistemic(
        video,
        asr_transcript="Can you Bonnie St book bad homemade guesting",
        asr_segments=[
            {
                "text": "Can you Bonnie St book bad homemade guesting",
                "no_speech_prob": 0.05,
                "avg_logprob": -0.2,
            }
        ],
    )

    assert evidence["raw_audio_signal_present"] is True
    assert (
        evidence["raw_audible_speech_technical_classification"]
        == "RECOGNIZABLE_UNEXPECTED_SPEECH"
    )


def test_evaluate_raw_audio_epistemic_signal_present_ambiguous_routes_human(
    tmp_path: Path,
) -> None:
    video = tmp_path / "tone.mp4"
    _make_tone_video(video)

    evidence = evaluate_raw_audio_epistemic(
        video,
        asr_transcript="Thank you.",
        asr_segments=[
            {"text": "Thank you.", "no_speech_prob": 0.816, "avg_logprob": -0.256},
        ],
    )

    assert evidence["raw_audio_signal_present"] is True
    assert evidence["raw_audible_speech_technical_classification"] == "HUMAN_REVIEW_REQUIRED"


def test_evaluate_raw_audio_epistemic_signal_present_empty_transcript_is_unresolved_not_safe(
    tmp_path: Path,
) -> None:
    """F15-G Audio Authority regression: reproduces the real Q5 near-miss
    shape -- real decoded signal present (peak well above the silence
    floor, matching Q5's real -11.1 dBFS measurement), Whisper returned a
    genuinely EMPTY transcript. A human listening to this exact Q5
    delivery heard audible narrator-like gibberish despite Whisper's
    empty output. This must NEVER resolve to a safe-sounding
    classification -- it must fail closed to SPEECH_SAFETY_UNRESOLVED,
    never NO_AUDIBLE_SPEECH (the prior, incorrect fallthrough)."""
    video = tmp_path / "tone.mp4"
    _make_tone_video(video)

    evidence = evaluate_raw_audio_epistemic(
        video,
        asr_transcript="",
        asr_segments=[],
    )

    assert evidence["raw_audio_signal_present"] is True
    assert (
        evidence["raw_audible_speech_technical_classification"]
        == "SPEECH_SAFETY_UNRESOLVED"
    )
    assert (
        evidence["raw_audible_speech_technical_classification"] != "NO_AUDIBLE_SPEECH"
    )


def test_evaluate_raw_audio_epistemic_no_signal_still_reports_no_signal_not_unresolved(
    tmp_path: Path,
) -> None:
    """Genuine digital silence (no real signal at all) must still resolve
    to the existing NO_AUDIBLE_SPEECH_NO_SIGNAL label -- the fix must not
    make every silent Clip unresolved, only the case where real signal
    exists but ASR evidence is empty/inconclusive."""
    video = tmp_path / "silent.mp4"
    _make_silent_video(video)

    evidence = evaluate_raw_audio_epistemic(
        video,
        asr_transcript="",
        asr_segments=[],
    )

    assert evidence["raw_audio_signal_present"] is False
    assert (
        evidence["raw_audible_speech_technical_classification"]
        == "NO_AUDIBLE_SPEECH_NO_SIGNAL"
    )


def test_evaluate_raw_audio_epistemic_signal_present_confident_speech_still_unauthorized(
    tmp_path: Path,
) -> None:
    """Existing correct behavior must be unchanged: confident, evidenced
    unauthorized speech still classifies as RECOGNIZABLE_UNEXPECTED_SPEECH,
    not swept into the new unresolved bucket."""
    video = tmp_path / "tone.mp4"
    _make_tone_video(video)

    evidence = evaluate_raw_audio_epistemic(
        video,
        asr_transcript="Can you Bonnie St book bad homemade guesting",
        asr_segments=[
            {
                "text": "Can you Bonnie St book bad homemade guesting",
                "no_speech_prob": 0.05,
                "avg_logprob": -0.2,
            }
        ],
    )

    assert (
        evidence["raw_audible_speech_technical_classification"]
        == "RECOGNIZABLE_UNEXPECTED_SPEECH"
    )
