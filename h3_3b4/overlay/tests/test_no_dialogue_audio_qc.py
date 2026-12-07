from pathlib import Path

from h3_studio.production import audio_policy
from h3_studio.production.post_render_quality import speech_quality


def _measurement(*, signal: str) -> audio_policy.AudioSignalMeasurement:
    if signal == "SILENT":
        return audio_policy.AudioSignalMeasurement(
            audio_stream_present=True,
            duration_sec=5.0,
            peak_dbfs=-80.0,
            rms_dbfs=-90.0,
        )
    return audio_policy.AudioSignalMeasurement(
        audio_stream_present=True,
        duration_sec=5.0,
        peak_dbfs=-20.0,
        rms_dbfs=-30.0,
    )


def test_no_dialogue_whisper_hallucination_is_preserved_but_does_not_fail(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        audio_policy,
        "measure_audio_signal",
        lambda _path: _measurement(signal="SILENT"),
    )
    transcript = "Hello friends Today I will show you how to make a beautiful"

    result = speech_quality(
        expected_text="",
        observed_transcript=transcript,
        silent=True,
        audio_path=Path("existing.mp4"),
        segments=[{"text": transcript, "no_speech_prob": 0.77, "avg_logprob": -0.8}],
    )

    assert result["status"] == "PASS"
    assert result["classification"] == "NO_SPEECH"
    assert result["asr_on_silence"] == "UNRELIABLE"
    assert result["asr_on_silence_transcript"] == transcript


def test_no_dialogue_confident_speech_blocks(monkeypatch) -> None:
    monkeypatch.setattr(
        audio_policy,
        "measure_audio_signal",
        lambda _path: _measurement(signal="SIGNAL_PRESENT"),
    )

    result = speech_quality(
        expected_text="",
        observed_transcript="hello there",
        silent=True,
        audio_path=Path("existing.mp4"),
        segments=[{"text": "hello there", "no_speech_prob": 0.05, "avg_logprob": -0.2}],
    )

    assert result["status"] == "BLOCKING"
    assert result["classification"] == "RECOGNIZABLE_UNEXPECTED_SPEECH"


def test_no_dialogue_ambiguous_speech_requires_human_review(monkeypatch) -> None:
    monkeypatch.setattr(
        audio_policy,
        "measure_audio_signal",
        lambda _path: _measurement(signal="SIGNAL_PRESENT"),
    )

    result = speech_quality(
        expected_text="",
        observed_transcript="Hello friends Today I will show you how to make a beautiful",
        silent=True,
        audio_path=Path("existing.mp4"),
        segments=[{"text": "hello", "no_speech_prob": 0.77, "avg_logprob": -0.8}],
    )

    assert result["status"] == "WARNING"
    assert result["classification"] == "WHISPER_LOW_CONFIDENCE"
    assert result["product_speech_safety"] == "PASS"


def test_exact_dialogue_qc_remains_strict() -> None:
    exact = speech_quality(
        expected_text="Second concluding part of the account.",
        observed_transcript="Second concluding part of the account.",
    )
    extra = speech_quality(
        expected_text="Second concluding part of the account.",
        observed_transcript="Second concluding part of the account. Extra words.",
    )

    assert exact["status"] == "PASS"
    assert extra["status"] == "BLOCKING"
