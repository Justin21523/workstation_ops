"""r5-v3.1 compiler: long-form dialogue shapes (pure Python), switch-off identity, ClipSpec field omission."""

import copy
import re

import pytest

from h3_studio.planning.h3_prompt_v3.compiler import V31Error, compile_v31, legal_frames
from h3_studio.planning.h3_prompt_v3.coverage import check_v31


def character(key, name):
    return {"character_id": name.lower(), "speaker_key": key, "name": name, "possessive": "his",
            "appearance": f"a boy called {name} in a plain shirt", "marker": f"the boy who is {name}"}


CAST = [character("s1", "Luca"), character("s2", "Alberto"), character("s3", "Giulia")]


def inputs(mode="START", seconds=None, **extra):
    base = {"characters": CAST, "mode": mode, "planned_frames": 124, "context_frames": 22,
            "scene": {"scene_id": "harbor", "location": "a harbor", "people_policy": "cast_only"},
            "voice_seconds": seconds or {"s1": 5.0, "s2": 5.0, "s3": 5.0}}
    base.update(extra)
    return base


def spec(*lines, present=None, **extra):
    base = {"purpose": "p", "story_intent": "s", "actions": "They stand by the water.", "audio": "Water laps the quay.",
            "camera": "Static medium shot.", "ending_state": "They stand by the water.", "continuity": "A harbor setting.",
            "style": "Warm animation.", "present_subject_keys": present or sorted({k for k, _ in lines}),
            "dialogue_turns": [{"order": i, "speaker_key": k, "text": t} for i, (k, t) in enumerate(lines, 1)]}
    base.update(extra)
    return base


def words(n):
    return " ".join(["word"] * n) + "."


def by_key(out):
    return {b["speaker_key"]: b for b in out["bindings"]}


def test_a_long_monologue_requires_split():
    out = compile_v31(spec(("s1", words(30))), inputs())
    assert out["split_required"] and out["frames"] == 141


def test_b_long_then_short_cuts_after_the_long_line():
    out = compile_v31(spec(("s1", words(10)), ("s2", words(3))), inputs())
    assert not out["split_required"] and out["shot_count"] == 2
    assert out["cuts"][0]["at_seconds"] == pytest.approx(0.3 + 2.5 + 0.2)
    assert "[Shot 2] At 00:03.000, the camera cuts" in out["prompt"]
    assert out["frames"] == legal_frames((0.3 + 3.25 + 0.4 + 1.0) * 24)
    assert check_v31(spec(("s1", words(10)), ("s2", words(3))), out) == []


def test_c_a_b_a_keeps_one_token_per_speaker():
    s = spec(("s2", words(3)), ("s1", words(8)), ("s2", words(3)))
    out = compile_v31(s, inputs())
    b = by_key(out)
    assert (b["s2"]["subject"], b["s2"]["sx"], b["s2"]["audio"]) == (1, 1, 1)
    assert (b["s1"]["subject"], b["s1"]["sx"], b["s1"]["audio"]) == (2, 2, 2)
    assert b["s2"]["ref_audio_input"] == "ref_audios.ref_audio_0" and b["s2"]["ref_image_input"] == "ref_images.ref_image_0"
    assert out["shot_count"] == 3 and [c["speaker_key"] for c in out["cuts"]] == ["s1", "s2"]
    assert not out["split_required"]
    assert re.findall(r"<Subject \d> \(S(\d)\)", out["prompt"].split("detailed_description:")[1]) == ["1", "2", "1"]
    assert check_v31(s, out) == []


def test_d_more_than_three_speaker_changes_requires_split():
    out = compile_v31(spec(*[(("s1", "s2")[i % 2], words(3)) for i in range(5)]), inputs())
    assert out["split_required"] and any("speaker changes" in r for r in out["split_reasons"])


def test_e_three_speakers_follow_speaking_order_and_audio_total():
    s = spec(("s3", words(3)), ("s1", words(3)), ("s2", words(3)))
    out = compile_v31(s, inputs())
    assert [(b["speaker_key"], b["sx"], b["audio"]) for b in out["bindings"]] == [("s3", 1, 1), ("s1", 2, 2), ("s2", 3, 3)]
    with pytest.raises(V31Error) as error:
        compile_v31(s, inputs(seconds={"s1": 6.0, "s2": 6.0, "s3": 6.0}))
    assert error.value.code == "VOICE_REFERENCE_DURATION"
    with pytest.raises(V31Error):
        compile_v31(s, inputs(seconds={"s1": 1.5, "s2": 5.0, "s3": 5.0}))


def test_f_very_short_line_requires_split():
    out = compile_v31(spec(("s1", words(8)), ("s2", "Yeah.")), inputs())
    assert out["split_required"] and any("shorter than" in r for r in out["split_reasons"])


def test_continue_adds_context_frames_and_shifts_cuts():
    s = spec(("s1", words(6)), ("s2", words(6)))
    start, cont = compile_v31(s, inputs()), compile_v31(s, inputs("CONTINUE"))
    assert cont["frames"] == start["frames"] + 17 * round((cont["frames"] - start["frames"]) / 17)
    assert cont["frames"] >= start["frames"] + 22
    assert cont["cuts"][0]["at_seconds"] - start["cuts"][0]["at_seconds"] == pytest.approx(22 / 24, abs=0.002)


def test_numbering_roster_experiment_and_continuous_two_shot():
    s = spec(("s2", words(6)), ("s1", words(6)), shot_plan="continuous_two_shot")
    out = compile_v31(s, inputs(settings={"numbering": "roster"}))
    assert by_key(out)["s2"]["sx"] == 2 and out["shot_count"] == 1 and out["voice_qc_required"]
    assert check_v31(s, out) == []


def test_blocking_priority_and_no_hardcoded_sides():
    s = spec(("s1", words(6)), present=["s1", "s2"])
    assert "side of the frame" not in compile_v31(s, inputs())["prompt"]
    scene = {"scene_id": "h", "location": "a harbor", "people_policy": "cast_only", "default_blocking": {"luca": "right"}}
    assert compile_v31(s, inputs(scene=scene))["blocking_source"]["s1"] == "scene_default"
    out = compile_v31(s, inputs(scene=scene, previous_blocking={"s1": "left"}))
    assert out["blocking_source"]["s1"] == "previous_approved_clip" and out["end_blocking"]["s1"] == "left"
    s["blocking"] = [{"speaker_key": "s1", "start": "center", "end": "right"}]
    out = compile_v31(s, inputs(scene=scene, previous_blocking={"s1": "left"}))
    assert out["blocking_source"]["s1"] == "clip_spec" and "from the center to the right" in out["prompt"]


def test_scene_authority_and_empty_policy():
    with pytest.raises(V31Error) as error:
        compile_v31(spec(("s1", words(6))), inputs(scene=None))
    assert error.value.code == "SCENE_AUTHORITY_MISSING"
    s = spec(present=["s1", "s2"])
    out = compile_v31(s, inputs(scene={"scene_id": "h", "location": "a harbor", "people_policy": "empty"}))
    assert out["bindings"] == [] and "<Subject" not in out["prompt"] and "<Audio" not in out["prompt"]
    assert out["frames"] == 124 and check_v31(s, out) == []


def test_pure():
    s = spec(("s1", words(6)))
    before = copy.deepcopy(s)
    assert compile_v31(s, inputs()) == compile_v31(s, inputs()) and s == before


def test_clip_spec_omits_unset_v31_fields():
    from h3_studio.planning.schemas import ClipSpec

    fields = {"scene_id", "blocking", "shot_plan"}
    assert fields <= set(ClipSpec.model_fields)
    built = ClipSpec.model_construct()
    assert not fields & set(built.model_dump(mode="json", warnings=False))


def test_switch_off_returns_the_same_request(monkeypatch):
    from h3_studio.planning.h3_prompt_v3 import apply

    class Clip:
        id = episode_id = "x"

    class Session:
        def get(self, model, key):
            return Clip() if model.__name__ == "Clip" else None

        def scalar(self, query):
            return None

    request = type("R", (), {"clip_id": "x"})()
    assert apply.maybe_apply_v31(Session(), request) is request


def test_link_planned_is_inert_when_switch_is_off(monkeypatch):
    from h3_studio.domain.enums import ClipStatus
    from h3_studio.planning.h3_prompt_v3 import apply

    clip = type("C", (), {"status": ClipStatus.PLANNED, "previous_canonical_clip_id": None})()
    monkeypatch.setattr(apply, "uses_v31", lambda session, clip_id: False)
    session = type("S", (), {"get": lambda self, model, key: clip})()
    assert apply.link_planned(session, "x") is False and clip.previous_canonical_clip_id is None
