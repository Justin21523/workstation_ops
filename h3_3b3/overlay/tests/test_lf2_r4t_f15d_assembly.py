from __future__ import annotations

import subprocess
import uuid
from types import SimpleNamespace

from h3_studio.production import episode_assembly
from h3_studio.production.episode_assembly import _export, validate_episode


def _make_source(path, *, size: str, rate: int) -> None:
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner",
            "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
            "-t", "0.7", "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-ar", "44100", "-ac", "1", str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-1000:]


def test_export_normalizes_media_and_applies_one_episode_loudness_policy(tmp_path) -> None:
    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    _make_source(first, size="320x240", rate=15)
    _make_source(second, size="640x360", rate=30)
    settings = SimpleNamespace(resolved_episode_export_root=tmp_path / "exports")
    episode = SimpleNamespace(episode_number=1)
    report = {
        "media": [
            {"clip_index": 1, "path": str(first)},
            {"clip_index": 2, "path": str(second)},
        ]
    }

    output, metadata = _export(settings, episode, report, "MASTER", uuid.uuid4())

    assert output.is_file()
    assert metadata["assembly_profile"]["fps"] == 24
    streams = metadata["probe"]["streams"]
    video = next(item for item in streams if item["codec_type"] == "video")
    audio = next(item for item in streams if item["codec_type"] == "audio")
    assert (video["width"], video["height"], video["r_frame_rate"]) == (736, 416, "24/1")
    assert (audio["sample_rate"], audio["channels"]) == ("48000", 2)
    assert metadata["assembly_profile"]["loudness_policy"]["per_clip_normalization"] is False


def test_legacy_active_speaker_boundary_is_warn_only_only_for_validation_export(
    tmp_path, monkeypatch
) -> None:
    video = tmp_path / "canonical" / "clip.mp4"
    latent = tmp_path / "latents" / "clip.safetensors"
    video.parent.mkdir()
    latent.parent.mkdir()
    video.write_bytes(b"video")
    latent.write_bytes(b"latent")
    candidate = SimpleNamespace(
        canonical_video_path=str(video),
        canonical_latent_path=str(latent),
        clip_spec_json={
            "dialogue_turns": [{"speaker_key": "s1"}],
            "bindings": [{"speaker_key": "s1", "character_label": "A", "audio_slot_index": 1}],
            "first_speaker": "s1",
            "last_speaker": "s1",
        },
        workflow_snapshot_json={"metadata": {}},
    )
    clip = SimpleNamespace(
        clip_index=1,
        status=SimpleNamespace(value="ACCEPTED"),
        canonical_candidate=candidate,
        previous_canonical_clip_id=None,
        expected_first_speaker=None,
        expected_last_speaker=None,
        actual_first_speaker=None,
        actual_last_speaker=None,
    )
    settings = SimpleNamespace(
        resolved_canonical_video_root=video.parent.resolve(),
        resolved_canonical_latent_root=latent.parent.resolve(),
    )
    monkeypatch.setattr(episode_assembly, "_sha256", lambda _path: "hash")
    monkeypatch.setattr(
        episode_assembly,
        "_probe",
        lambda _path: {
            "streams": [
                {"codec_type": "video", "width": 736, "height": 416},
                {"codec_type": "audio", "sample_rate": "32000"},
            ],
            "format": {"duration": "1.0"},
        },
    )
    monkeypatch.setattr(episode_assembly, "_filter_events", lambda *_args: [])
    monkeypatch.setattr(episode_assembly, "_mean_volume_db", lambda *_args, **_kwargs: -20.0)
    episode = SimpleNamespace(clips=[clip], project=SimpleNamespace(settings_json={}))

    strict = validate_episode(None, episode, settings)
    validation = validate_episode(
        None,
        episode,
        settings,
        allow_incomplete_speaker_boundaries=True,
    )

    assert strict["passed"] is False
    assert any("speaker boundary is incomplete" in item for item in strict["critical_failures"])
    assert validation["passed"] is True
    assert any("human review required" in item for item in validation["warnings"])
