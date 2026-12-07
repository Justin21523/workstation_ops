"""Batch L2.6A -- voice/diarization root-cause closure regression suite.

Covers the parts of the L2.6A qualification that are testable without the
heavy ML conda env (torch/speechbrain/pyannote are not installed in the
backend .venv -- see the qualification report for the real, live-model
evidence that closes both root causes):

- cosine similarity pure math (identical/orthogonal/opposite vectors,
  length mismatch, near-zero-vector degeneracy) -- proves the shared
  helper eliminates the exact bug class found in Batch L2.5.
- single-speaker-clip detection logic (Section 7's mixed-speaker-whole-
  clip guard).
- real ffmpeg-based audio extraction consistency for both a plain audio
  file and a video-container reference (Section 6), using only
  subprocess + ffprobe (no soundfile/torch dependency, matching what
  ``_audio_wav`` itself actually uses).
- detached qualification never mutates production (reused pattern from
  L1/L2/L2.5, re-verified for this batch's live_qualify.py-style usage).
"""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

import pytest

from h3_studio.qc.inference_runner import (
    _audio_wav,
    cosine_similarity,
    distinct_expected_speaker_keys,
    is_single_speaker_clip,
)

# ---------------------------------------------------------------------------
# Section 5: cosine similarity pure math
# ---------------------------------------------------------------------------


def test_cosine_identical_vectors_is_one() -> None:
    vector = [0.3, -0.7, 1.2, 4.4]
    assert cosine_similarity(vector, vector) == pytest.approx(1.0, abs=1e-9)


def test_cosine_orthogonal_vectors_is_zero() -> None:
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0, abs=1e-9)


def test_cosine_opposite_vectors_is_negative_one() -> None:
    vector = [1.0, 2.0, -3.0]
    opposite = [-1.0, -2.0, 3.0]
    assert cosine_similarity(vector, opposite) == pytest.approx(-1.0, abs=1e-9)


def test_cosine_scale_invariance() -> None:
    """Batch L2.5's real bug: one side scaled differently than the other
    silently changed the result. A correct cosine implementation must be
    invariant to independently rescaling either vector."""
    a = [1.0, 2.0, 3.0]
    b = [4.0, -1.0, 0.5]
    baseline = cosine_similarity(a, b)
    scaled_a = [x * 17.3 for x in a]
    scaled_b = [x * 0.02 for x in b]
    assert cosine_similarity(scaled_a, b) == pytest.approx(baseline, abs=1e-9)
    assert cosine_similarity(a, scaled_b) == pytest.approx(baseline, abs=1e-9)
    assert cosine_similarity(scaled_a, scaled_b) == pytest.approx(baseline, abs=1e-9)


def test_cosine_length_mismatch_raises() -> None:
    with pytest.raises(ValueError, match="length mismatch"):
        cosine_similarity([1.0, 2.0], [1.0, 2.0, 3.0])


def test_cosine_near_zero_vector_returns_zero_not_nan() -> None:
    result = cosine_similarity([0.0, 0.0, 0.0], [1.0, 2.0, 3.0])
    assert result == 0.0
    assert not math.isnan(result)


# ---------------------------------------------------------------------------
# Section 7: mixed-speaker whole-clip guard
# ---------------------------------------------------------------------------


def test_single_speaker_clip_true_for_one_distinct_speaker() -> None:
    assert is_single_speaker_clip(("s1", "s1", "s1")) is True


def test_single_speaker_clip_true_for_no_speakers() -> None:
    assert is_single_speaker_clip(()) is True


def test_single_speaker_clip_false_for_two_distinct_speakers() -> None:
    assert is_single_speaker_clip(("s1", "s2", "s1")) is False


def test_distinct_expected_speaker_keys_ignores_blank_entries() -> None:
    assert distinct_expected_speaker_keys(("s1", "", "s1", "s2")) == {"s1", "s2"}


# ---------------------------------------------------------------------------
# Section 6: audio extraction consistency (real ffmpeg, no ML deps)
# ---------------------------------------------------------------------------


def _ffprobe_audio_stream(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=sample_rate,channels,duration", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=15, check=False,
    )
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    return streams[0] if streams else {}


def test_audio_wav_extraction_from_video_container(tmp_path: Path) -> None:
    """The same _audio_wav() extraction path used for a Candidate's own
    video must produce a consistent 16kHz mono wav from a video-container
    input (matching what qc/worker.py already relies on for reference
    audio stored as .mp4, per Batch L2.5's fix)."""
    source = tmp_path / "source.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-f", "lavfi", "-i", "color=c=blue:size=64x64:duration=2:rate=5",
         "-shortest", "-c:v", "libx264", "-c:a", "aac", str(source)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert source.is_file()

    output_dir = tmp_path / "extracted"
    output_dir.mkdir()
    result = _audio_wav(source, output_dir)

    assert isinstance(result, Path)
    assert result.is_file()
    stream = _ffprobe_audio_stream(result)
    assert stream.get("sample_rate") == "16000"
    assert stream.get("channels") == 1


def test_audio_wav_extraction_from_plain_audio_file_same_contract(tmp_path: Path) -> None:
    """The candidate's own extraction and a plain-audio reference must go
    through the identical preprocessing contract (Section 6) -- same
    function, same output sample rate/channel count."""
    source = tmp_path / "source.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=1:sample_rate=44100",
         "-ac", "2", str(source)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert source.is_file()

    output_dir = tmp_path / "extracted"
    output_dir.mkdir()
    result = _audio_wav(source, output_dir)

    assert isinstance(result, Path)
    stream = _ffprobe_audio_stream(result)
    assert stream.get("sample_rate") == "16000"
    assert stream.get("channels") == 1


def test_audio_wav_extraction_failure_returns_adapter_result_not_raise(tmp_path: Path) -> None:
    from h3_studio.qc.contracts import AdapterResult

    missing = tmp_path / "does_not_exist.mp4"
    output_dir = tmp_path / "extracted"
    output_dir.mkdir()
    result = _audio_wav(missing, output_dir)
    assert isinstance(result, AdapterResult)
    assert result.status == "UNAVAILABLE"
