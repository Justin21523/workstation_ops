"""r5-v3.3: context lead, lead styles, project visual style, leveled and crossfaded assembly."""

import subprocess

from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.production import episode_assembly as assembly
from tests.test_h3_prompt_v31 import inputs, spec, words


def modern(**extra):
    return inputs(compiler="r5-v3.3", **extra)


def test_context_clip_reserves_a_lead_after_the_context_head():
    s = spec(("s1", words(14)))
    old = compile_v31(s, inputs(compiler="r5-v3.2", mode="CONTINUE"))
    new = compile_v31(s, modern(mode="CONTINUE"))
    assert new["context_lead_sec"] == round(22 / 24 + 0.3, 3) and old["context_lead_sec"] is None
    assert new["content_seconds"] == round(old["content_seconds"] + 0.3, 3)
    assert compile_v31(s, modern())["context_lead_sec"] is None  # START has no head to lose


def test_breath_style_adds_one_action_before_the_line_only_for_context_clips():
    s = spec(("s1", words(5)), present=["s1", "s2"])
    out = compile_v31(s, modern(mode="CONTINUE", settings={"lead_style": "breath"}))
    assert out["prompt"].index("draws a soft breath") < out["prompt"].index("<d>") and check_v31(s, out) == []
    assert "soft breath" not in compile_v31(s, modern(mode="CONTINUE"))["prompt"]
    assert "soft breath" not in compile_v31(s, modern(settings={"lead_style": "breath"}))["prompt"]


def test_project_visual_style_reaches_every_prompt():
    look = "stylized 3D animated feature film look"
    for s in (spec(("s1", words(5))), spec(present=[])):
        extra = {"visual_style": look}
        if not s.get("dialogue_turns"):
            extra["scene"] = {**inputs()["scene"], "people_policy": "empty"}
        out = compile_v31(s, modern(**extra))
        assert f"The visual style is: {look}." in out["prompt"] and check_v31(s, out) == []


def _clip(path, volume, seconds):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s=736x416:r=24:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=300:sample_rate=48000:duration={seconds}", "-af", f"volume={volume}dB",
                    "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)


def test_leveling_evens_out_loudness_without_changing_duration(tmp_path):
    parts = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    _clip(parts[0], 12, 2)
    _clip(parts[1], -8, 2)
    listing = tmp_path / "list.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    joined, out = tmp_path / "joined.mp4", tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)], check=True)
    media = [{"path": str(p)} for p in parts]
    assembly._level_and_crossfade(media, parts, joined, out)
    assert abs(media[0]["leveling"]["gain_db"] - media[1]["leveling"]["gain_db"]) > 15
    before = assembly._mean_volume_db(out, start_sec=1.0, duration_sec=0.5)
    after = assembly._mean_volume_db(out, start_sec=2.5, duration_sec=0.5)
    assert abs(before - after) < 1.5
    assert abs(float(assembly._probe(out)["format"]["duration"]) - 4.0) < 0.15


def test_lead_never_takes_room_from_the_words():
    from h3_studio.planning.h3_prompt_v3.turns import expand_spec
    from tests.test_h3_prompt_v31 import CAST

    line = words(18)
    assert len(expand_spec(spec(("s1", line)), CAST)) == 1
    out = compile_v31(spec(("s1", line)), modern(mode="CONTINUE"))
    assert not out["split_required"]
