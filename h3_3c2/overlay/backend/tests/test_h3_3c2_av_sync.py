"""Tests for H3-3c-2 deterministic integer-frame assembly & zero A/V drift."""

from __future__ import annotations

import json
import subprocess
import uuid
from types import SimpleNamespace

from h3_studio.production.episode_assembly import _export


def _make_clip(path, *, dur: float, freq: int, rate: int = 24, size: str = "736x416") -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration={dur}",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={dur}",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2",
            str(path),
        ],
        check=True,
    )


def _probe_pts_and_av(path) -> tuple[int, float, float, float]:
    pr = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
            capture_output=True, text=True, check=True,
        ).stdout
    )
    vs = next(s for s in pr["streams"] if s["codec_type"] == "video")
    aus = next(s for s in pr["streams"] if s["codec_type"] == "audio")
    vfr = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    pts = [float(ln.split(",")[0]) for ln in vfr if ln.strip()]
    max_err_ms = max(abs((pts[i + 1] - pts[i]) * 1000.0 - 1000.0 / 24.0) for i in range(len(pts) - 1))
    av_ms = abs(float(vs["duration"]) - float(aus["duration"])) * 1000.0
    return len(pts), max_err_ms, av_ms, float(vs["duration"])


def test_multiclip_leveled_export_has_constant_frame_deltas_and_sub_15ms_av_sync(tmp_path):
    media = []
    # 12 clips with non-integer frame trims (the exact shape that previously drifted)
    trims = [
        (0.716, 2.0), (0.0, 1.5), (0.236, 1.8), (0.0, 1.75),
        (0.47, 1.9), (0.0, 1.6), (0.13, 1.55), (0.0, 1.45),
        (0.31, 1.7), (0.0, 1.85), (0.46, 1.95), (0.0, 1.53),
    ]
    for idx, (s, e) in enumerate(trims, 1):
        p = tmp_path / f"src_{idx:02d}.mp4"
        _make_clip(p, dur=2.2, freq=330 + idx * 30)
        media.append({
            "clip_index": idx,
            "path": str(p),
            "duration_sec": 2.2,
            "level_clips": True,
            "trim": {"start_sec": s, "end_sec": e, "removed_head_sec": s, "removed_tail_sec": round(2.2 - e, 3)},
        })
    settings = SimpleNamespace(resolved_episode_export_root=tmp_path / "exports")
    episode = SimpleNamespace(episode_number=1)
    output, _ = _export(settings, episode, {"media": media}, "PREVIEW", uuid.uuid4())
    frames, max_err_ms, av_ms, _ = _probe_pts_and_av(output)
    assert frames == sum(m["exact_frames"] for m in media)
    assert max_err_ms < 1.0, f"Frame delta jitter {max_err_ms:.3f}ms"
    assert av_ms <= 15.0, f"A/V drift {av_ms:.2f}ms > 15ms"


def test_switch_off_unleveled_export_preserves_contract_and_av_sync(tmp_path):
    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    _make_clip(a, dur=1.2, freq=440, rate=15, size="320x240")
    _make_clip(b, dur=1.2, freq=660, rate=30, size="640x360")
    settings = SimpleNamespace(resolved_episode_export_root=tmp_path / "exports")
    episode = SimpleNamespace(episode_number=2)
    output, _ = _export(
        settings,
        episode,
        {"media": [{"clip_index": 1, "path": str(a)}, {"clip_index": 2, "path": str(b)}]},
        "MASTER",
        uuid.uuid4(),
    )
    frames, max_err_ms, av_ms, _ = _probe_pts_and_av(output)
    assert frames > 40
    assert max_err_ms < 1.0
    assert av_ms <= 25.0
