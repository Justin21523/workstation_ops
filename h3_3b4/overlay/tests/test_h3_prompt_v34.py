"""r5-v3.4: switch modes, cut to the speaker, positive empty scene, scene reference picture, speech-gated leveling."""

import subprocess

from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.turns import expand_spec, resolve_switch
from h3_studio.production import episode_assembly as assembly
from tests.test_h3_prompt_v31 import CAST, inputs, spec, words


def modern(**extra):
    return inputs(compiler="r5-v3.4", **extra)


def test_switch_mode_changes_only_the_role_of_a_speaker_change():
    s = spec(("s1", words(8)), ("s2", words(2)))
    assert expand_spec(s, CAST, "short")[1]["role"] == "SPEAKER_FIX"
    assert expand_spec(s, CAST, "start")[1]["role"] == "START"
    assert resolve_switch(None, 3) == resolve_switch("auto", 3)


def test_cut_to_frames_only_the_speaker():
    s = spec(("s2", words(2)), present=["s1", "s2"])
    out = compile_v31(s, modern(cut_to="s2"))
    assert [b["speaker_key"] for b in out["bindings"]] == ["s2"] and out["cut_to"] == "s2"
    assert "A medium close-up frames <Subject 1>" in out["prompt"] and check_v31(s, out) == []


def test_positive_empty_scene_avoids_naming_people():
    s = spec(present=[])
    scene = {**inputs()["scene"], "people_policy": "empty"}
    old = compile_v31(s, modern(scene=scene))
    new = compile_v31(s, modern(scene=scene, settings={"empty_style": "positive"}))
    assert "people" in old["prompt"] and "people" not in new["prompt"] and check_v31(s, new) == []


def test_scene_picture_is_an_environment_subject():
    s = spec(present=[])
    scene = {**inputs()["scene"], "people_policy": "empty"}
    out = compile_v31(s, modern(scene=scene, scene_picture={"reference_id": "x"}))
    assert "<Subject 1> is the environment in <Picture 1>" in out["prompt"]
    assert "[reference generation] " in out["prompt"] and "audio reference" not in out["prompt"]
    assert out["environment"]["ref_image_input"] == "ref_images.ref_image_0" and check_v31(s, out) == []
    talk = spec(("s1", words(5)), present=["s1", "s2"])
    out = compile_v31(talk, modern(scene_picture={"reference_id": "x"}))
    assert out["environment"]["picture_slot"] == 3 and check_v31(talk, out) == []


def test_speaker_change_keeps_the_configured_gap():
    def item(speaker, start, end):
        return {"duration_sec": 6.0, "trim": {"start_sec": 0, "end_sec": 6}, "speech": {"in": start, "out": end, "first": speaker, "last": speaker}}

    a, b, c = item("s1", 1.0, 3.0), item("s2", 0.5, 2.0), item("s2", 0.5, 2.0)
    assembly._tighten_speaker_changes([a, b, c], 0.24)
    assert abs((a["trim"]["end_sec"] - 3.0) + (0.5 - b["trim"]["start_sec"]) - 0.24) < 1e-6
    assert b["trim"]["end_sec"] == 6 and c["trim"]["start_sec"] == 0


def test_speech_loudness_ignores_room_sound_between_words(tmp_path):
    path = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=3",
                    "-af", "volume='if(between(t,1,1.6),1,0.05)':eval=frame", str(path)], check=True)
    loud = assembly._speech_lufs(path, [[1.0, 1.6]])
    assert loud - assembly._integrated_lufs(path) > -1 and loud - assembly._speech_lufs(path, [[0.0, 0.6]]) > 15


def test_default_switch_is_the_short_context_join():
    s = spec(("s1", words(8)), ("s2", words(2)))
    assert resolve_switch("auto", 2) == "short" and expand_spec(s, CAST)[1]["role"] == "SPEAKER_FIX"


def test_positive_empty_scene_is_framed_wide():
    s = spec(present=[])
    s["camera"] = "Medium two-shot, camera holds steady"
    out = compile_v31(s, modern(scene={**inputs()["scene"], "people_policy": "empty"}, settings={"empty_style": "positive"}))
    assert "A wide establishing shot frames" in out["prompt"]


def test_empty_scene_default_is_the_positive_description():
    from h3_studio.api.routes.prompt_v3 import OptionsRequest

    assert OptionsRequest().empty_style == "positive"
