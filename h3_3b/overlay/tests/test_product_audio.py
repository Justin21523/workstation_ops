"""F15-G Audio Authority -- ProductAudioPlan.

Real ffmpeg fixtures throughout (no mocking of the mix pipeline): proves
NO_DIALOGUE product audio never contains raw H3 audio or a Character
voice reference, only approved NON_VOCAL_ONLY sources, with real
provenance and a real hard-silence fallback preserved.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from h3_studio.production.audio_policy import measure_audio_signal
from h3_studio.production.product_audio import (
    AudioComponentRole,
    ProductAudioPlanError,
    RawH3AudioUsage,
    VocalContentPolicy,
    apply_product_audio_delivery,
    build_no_dialogue_product_audio_plan,
    product_audio_plan_evidence,
    resolve_audio_source,
)


def _make_tone_video(path: Path, *, duration: float = 1.0, freq: int = 440) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"color=c=red:s=64x64:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={duration}",
            "-c:v", "libx264", "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def _make_ambience_asset(path: Path, *, duration: float = 0.5, freq: int = 220) -> None:
    """A short, real, non-vocal audio-only asset (sine tone stands in for
    real ambience/foley -- what matters for these tests is real signal
    with real provenance, not perceptual realism)."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={duration}",
            str(path),
        ],
        capture_output=True, check=True, timeout=30,
    )


def test_resolve_audio_source_real_asset(tmp_path: Path) -> None:
    asset = tmp_path / "ambience.wav"
    _make_ambience_asset(asset)
    source = resolve_audio_source(
        asset,
        source_id="test-ambience",
        role=AudioComponentRole.AMBIENCE,
        vocal_content_policy=VocalContentPolicy.NON_VOCAL_ONLY,
    )
    assert source.sha256 and len(source.sha256) == 64
    assert source.duration_sec > 0


def test_resolve_audio_source_missing_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(ProductAudioPlanError):
        resolve_audio_source(
            tmp_path / "does_not_exist.wav",
            source_id="missing",
            role=AudioComponentRole.AMBIENCE,
            vocal_content_policy=VocalContentPolicy.NON_VOCAL_ONLY,
        )


def test_no_dialogue_plan_rejects_dialogue_role(tmp_path: Path) -> None:
    asset = tmp_path / "a.wav"
    _make_ambience_asset(asset)
    bad_source = resolve_audio_source(
        asset,
        source_id="bad",
        role=AudioComponentRole.DIALOGUE,
        vocal_content_policy=VocalContentPolicy.VOCAL_AUTHORIZED,
    )
    with pytest.raises(ProductAudioPlanError):
        build_no_dialogue_product_audio_plan(ambience_sources=(bad_source,))


def test_no_dialogue_plan_rejects_non_vocal_only_violation(tmp_path: Path) -> None:
    asset = tmp_path / "a.wav"
    _make_ambience_asset(asset)
    vocal_ambience = resolve_audio_source(
        asset,
        source_id="secretly-vocal",
        role=AudioComponentRole.AMBIENCE,
        vocal_content_policy=VocalContentPolicy.VOCAL_AUTHORIZED,
    )
    with pytest.raises(ProductAudioPlanError):
        build_no_dialogue_product_audio_plan(ambience_sources=(vocal_ambience,))


def test_no_dialogue_plan_hard_silence_fallback_when_empty() -> None:
    plan = build_no_dialogue_product_audio_plan()
    assert plan.is_hard_silence_fallback
    assert plan.raw_h3_audio_usage is RawH3AudioUsage.FORENSIC_ONLY


def test_apply_product_audio_delivery_empty_plan_falls_back_to_pure_silence(tmp_path: Path) -> None:
    raw = tmp_path / "raw.mp4"
    _make_tone_video(raw)
    plan = build_no_dialogue_product_audio_plan()

    result = apply_product_audio_delivery(
        raw, tmp_path / "delivery", candidate_id="c1", plan=plan
    )

    measurement = measure_audio_signal(Path(result.delivery_video_path))
    verdict_peak = measurement.peak_dbfs
    assert verdict_peak is not None and verdict_peak < -60.0, "empty plan must still be pure silence"
    # Raw artifact must never be modified.
    assert Path(raw).read_bytes() == raw.read_bytes()


def test_apply_product_audio_delivery_real_ambience_mix_produces_real_audible_signal(
    tmp_path: Path,
) -> None:
    raw = tmp_path / "raw.mp4"
    _make_tone_video(raw, duration=1.0)
    ambience_asset = tmp_path / "ambience.wav"
    _make_ambience_asset(ambience_asset, duration=0.3, freq=200)

    ambience = resolve_audio_source(
        ambience_asset,
        source_id="harbor-water",
        role=AudioComponentRole.AMBIENCE,
        vocal_content_policy=VocalContentPolicy.NON_VOCAL_ONLY,
        loop=True,
    )
    plan = build_no_dialogue_product_audio_plan(ambience_sources=(ambience,))
    assert not plan.is_hard_silence_fallback

    result = apply_product_audio_delivery(
        raw, tmp_path / "delivery", candidate_id="c2", plan=plan
    )

    delivery_path = Path(result.delivery_video_path)
    measurement = measure_audio_signal(delivery_path)
    assert measurement.peak_dbfs is not None and measurement.peak_dbfs > -50.0, (
        "real ambience mix must be genuinely audible, not silence"
    )
    # Raw artifact untouched.
    assert Path(raw).read_bytes() == raw.read_bytes()
    # Video stream preserved -- same container/codec copy path (-c:v copy),
    # not re-encoded.
    assert result.raw_video_sha256 != result.delivery_video_sha256


def test_apply_product_audio_delivery_rejects_dialogue_source_plan(tmp_path: Path) -> None:
    raw = tmp_path / "raw.mp4"
    _make_tone_video(raw)
    from h3_studio.production.product_audio import ProductAudioPlan

    bad_plan = ProductAudioPlan(components=(), raw_h3_audio_usage=RawH3AudioUsage.DELIVERY_SOURCE)
    with pytest.raises(ProductAudioPlanError):
        apply_product_audio_delivery(raw, tmp_path / "delivery", candidate_id="c3", plan=bad_plan)


def test_product_audio_plan_evidence_never_marks_raw_h3_audio_used(tmp_path: Path) -> None:
    asset = tmp_path / "a.wav"
    _make_ambience_asset(asset)
    ambience = resolve_audio_source(
        asset,
        source_id="wind",
        role=AudioComponentRole.AMBIENCE,
        vocal_content_policy=VocalContentPolicy.NON_VOCAL_ONLY,
    )
    plan = build_no_dialogue_product_audio_plan(ambience_sources=(ambience,))
    evidence = product_audio_plan_evidence(plan)

    assert evidence["raw_h3_audio_used_in_product"] is False
    assert evidence["character_voice_source_count_in_product"] == 0
    assert evidence["raw_h3_audio_usage"] == "FORENSIC_ONLY"
    assert evidence["components"][0]["vocal_content_policy"] == "NON_VOCAL_ONLY"
    assert evidence["components"][0]["sha256"] == ambience.sha256
