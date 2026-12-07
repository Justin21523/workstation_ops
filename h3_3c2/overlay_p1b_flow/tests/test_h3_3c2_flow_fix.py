"""Unit tests for H3-3c-2 Phase 1b Step 1 (flow fix: 0.25s tail pad, continuation momentum, qsin crossfade)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.turns import expand_spec
from h3_studio.production import episode_assembly as assembly
from h3_studio.production.latent_trim import TRIM_TAIL_PAD_SEC, compute_trim_cut
from tests.test_h3_prompt_v31 import CAST, inputs, spec, words


def test_trim_tail_pad_is_025_sec_and_protects_syllable_tails() -> None:
    assert TRIM_TAIL_PAD_SEC == 0.25
    # speech_out=3.70s (P4_99601 clip 5 case): 3.70 + 0.25 = 3.95s -> step up from 90 (3.75s) to 107 (4.458s)
    f_cut, t_v, _t_a = compute_trim_cut(3.70, 32)
    assert f_cut == 107 and t_v == 32
    assert round(f_cut / 24.0 - 3.70, 3) >= 0.25
    # When speech_out + 0.25 exceeds total clip length (42 video steps = 141 frames = 5.875s), clamps cleanly without slicing shorter
    f_full, t_v_full, _ = compute_trim_cut(5.70, 42)
    assert f_full == 141 and t_v_full == 42


def test_continuation_next_same_speaker_removes_mouth_close_freeze() -> None:
    text = " ".join(["First sentence goes on cleanly today."] * 4)
    segments = expand_spec(spec(("s1", text)), CAST)
    assert len(segments) >= 2
    assert segments[0]["spec"]["continuation_next_same_speaker"] is True
    assert "continuation_next_same_speaker" not in segments[-1]["spec"]

    out_mid = compile_v31(segments[0]["spec"], inputs(compiler="r5-v3.4"))
    assert out_mid["continuation_next_same_speaker"] is True
    assert "maintains natural speaking momentum" in out_mid["prompt"]
    assert "closes his lips" not in out_mid["prompt"]
    assert "at rest with mouths closed" not in out_mid["prompt"]
    assert check_v31(segments[0]["spec"], out_mid) == []

    out_end = compile_v31(segments[-1]["spec"], inputs(compiler="r5-v3.4", mode="CONTINUE"))
    assert out_end["continuation_next_same_speaker"] is False
    assert "closes his lips" in out_end["prompt"]
    assert check_v31(segments[-1]["spec"], out_end) == []


def test_speaker_change_tighten_and_qsin_crossfade(tmp_path: Path) -> None:
    media = [
        {"clip_index": 1, "duration_sec": 5.0, "trim": {"start_sec": 0.0, "end_sec": 5.0, "removed_head_sec": 0.0, "removed_tail_sec": 0.0}, "trim_locked_end": True, "speech": {"in": 0.4, "out": 3.0, "last": "s1", "words": []}},
        {"clip_index": 2, "duration_sec": 5.0, "trim": {"start_sec": 0.0, "end_sec": 5.0, "removed_head_sec": 0.0, "removed_tail_sec": 0.0}, "speech": {"in": 0.6, "out": 2.8, "first": "s2", "words": []}},
    ]
    # trim_locked_end=True preserves exact F_cut tail (which now includes >= 0.25s tail pad)
    media[0]["trim"]["end_sec"] = 3.75
    assembly._tighten_speaker_changes(media, 0.25)
    assert media[0]["trim"]["end_sec"] == 3.75

    # Verify _level_and_crossfade runs with c1=qsin:c2=qsin and keeps exact frame duration
    parts = []
    for name in ("p1.mp4", "p2.mp4"):
        p = tmp_path / name
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=736x416:r=24:d=2",
             "-f", "lavfi", "-i", "sine=frequency=280:sample_rate=48000:duration=2",
             "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(p)],
            check=True,
        )
        parts.append(p)
    joined = tmp_path / "joined.mov"
    l_txt = tmp_path / "l.txt"
    l_txt.write_text(f"file '{parts[0]}'\nfile '{parts[1]}'\n")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(l_txt),
         "-c:v", "copy", "-an", str(joined)],
        check=True,
    )
    out = tmp_path / "out.mp4"
    assembly._level_and_crossfade(
        [{"path": str(parts[0]), "exact_frames": 48}, {"path": str(parts[1]), "exact_frames": 48}],
        parts, joined, out,
    )
    pr = assembly._probe(out)
    v_dur = float(next(s for s in pr["streams"] if s["codec_type"] == "video")["duration"])
    a_dur = float(next(s for s in pr["streams"] if s["codec_type"] == "audio")["duration"])
    assert abs(v_dur - a_dur) <= 0.002
