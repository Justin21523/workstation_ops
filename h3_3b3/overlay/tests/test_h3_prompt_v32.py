"""r5-v3.2: one voice per Clip (turn_split / duration_split), vocal events, spatial blocking, new migration."""

import copy

import pytest

from h3_studio.planning.h3_prompt_v3.apply import spatial_sides
from h3_studio.planning.h3_prompt_v3.compiler import V31Error, compile_v31, word_count
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.turns import expand_spec
from tests.test_h3_prompt_v31 import CAST, inputs, spec, words


def modern(**extra):
    return inputs(compiler="r5-v3.2", **extra)


def test_legacy_inputs_still_compile_as_v31():
    out = compile_v31(spec(("s1", words(5)), ("s2", words(5))), inputs())
    assert out["compiler_version"] == "r5-v3.1" and not out["turn_split"] and not out["split_required"]


def test_two_speakers_report_turn_split_unless_explicitly_allowed():
    two = spec(("s1", words(5)), ("s2", words(5)))
    out = compile_v31(two, modern())
    assert out["turn_split"] and out["split_required"] and out["split_reasons"][0].startswith("turn_split")
    allowed = compile_v31(two, modern(settings={"allow_multi_voice": True}))
    assert not allowed["split_required"] and "<Audio 2>" in allowed["prompt"]


def test_one_speaker_attaches_only_that_voice_and_listeners_get_pictures():
    s = spec(("s2", words(6)), present=["s1", "s2", "s3"])
    out = compile_v31(s, modern())
    assert not out["split_required"]
    assert [(b["speaker_key"], b["audio"]) for b in out["bindings"]] == [("s2", 1), ("s1", None), ("s3", None)]
    assert "<Audio 2>" not in out["prompt"] and "listens with lips gently closed" in out["prompt"]
    assert check_v31(s, out) == []


def test_turn_expansion_roles_and_merging():
    segments = expand_spec(spec(("s2", words(5)), ("s2", words(4)), ("s1", words(6)), ("s2", words(5))), CAST)
    assert [(s["speaker_key"], s["role"], len(s["spec"]["dialogue_turns"])) for s in segments] == [
        ("s2", "INHERIT", 2), ("s1", "SPEAKER_FIX", 1), ("s2", "SPEAKER_FIX", 1)]
    cut = expand_spec(spec(("s1", words(5)), ("s2", words(5)), shot_plan="cut"), CAST)
    assert [s["role"] for s in cut] == ["INHERIT", "START"] and cut[1]["spec"]["shot_plan"] is None
    for segment in segments:
        assert not compile_v31(segment["spec"], modern())["split_required"]


def test_single_speaker_is_unchanged():
    one = spec(("s1", words(6)))
    segments = expand_spec(one, CAST)
    assert len(segments) == 1 and segments[0]["spec"] is one


def test_long_monologue_duration_split_at_punctuation():
    text = " ".join(["one two three four five six seven eight nine."] * 5)  # 45 words
    segments = expand_spec(spec(("s1", text)), CAST)
    assert len(segments) >= 3 and [s["role"] for s in segments[1:]] == ["CONTINUE"] * (len(segments) - 1)
    joined = " ".join(t["text"] for s in segments for t in s["spec"]["dialogue_turns"])
    assert joined == text and word_count(joined) == 45
    for segment in segments:
        out = compile_v31(segment["spec"], modern(mode="CONTINUE"))
        assert not out["split_required"] and out["frames"] <= 141 + 22 + 17


def test_unsplittable_line_is_an_error():
    with pytest.raises(V31Error, match="DIALOGUE_UNSPLITTABLE"):
        expand_spec(spec(("s1", words(40))), CAST)


def test_vocal_event_is_written_for_its_owner_and_checked():
    s = spec(("s1", words(5)), intentional_vocal_events=["Luca laughs warmly after the line"], present=["s1", "s2"])
    out = compile_v31(s, modern())
    assert "wordless laugh in the voice timbre of <Audio 1>" in out["prompt"]
    assert out["prompt"].index("</d>") < out["prompt"].index("wordless laugh")
    assert check_v31(s, out) == []
    broken = copy.deepcopy(out)
    broken["prompt"] = broken["prompt"].replace("wordless laugh", "")
    assert "INTENTIONAL_VOCAL_EVENTS" in check_v31(s, broken)


@pytest.mark.parametrize("event,code", [("Luca sneezes", "VOCAL_EVENT_UNSUPPORTED"), ("Somebody laughs", "VOCAL_EVENT_OWNER_MISSING")])
def test_vocal_events_are_never_dropped_silently(event, code):
    with pytest.raises(V31Error, match=code):
        compile_v31(spec(("s1", words(5)), intentional_vocal_events=[event], present=["s1", "s2"]), modern())


def test_vocal_event_of_a_listener_becomes_its_own_turn():
    segments = expand_spec(spec(("s1", words(5)), intentional_vocal_events=["Alberto laughs after"], present=["s1", "s2"]), CAST)
    assert [(s["speaker_key"], len(s["spec"]["dialogue_turns"])) for s in segments] == [("s1", 1), ("s2", 0)]


def test_spatial_blocking_ranks_after_clipspec_blocking_and_before_previous():
    raw = {"bindings": [{"subject_index": 1, "speaker_key": "s1"}], "spatial_blocking": [{"subject_index": 1, "horizontal_zone": "RIGHT"}]}
    assert spatial_sides(raw) == {"s1": "right"}
    out = compile_v31(spec(("s1", words(5))), modern(spatial_sides={"s1": "right"}, previous_blocking={"s1": "left"}))
    assert out["blocking_source"]["s1"] == "spatial_blocking" and out["blocking"]["s1"]["start"] == "right"


def test_more_than_nine_pictures_is_rejected():
    cast = [{**CAST[0], "speaker_key": f"s{i}", "name": f"N{i}", "character_id": f"n{i}"} for i in range(10)]
    with pytest.raises(V31Error, match="TOO_MANY_PICTURE_REFERENCES"):
        compile_v31(spec(("s0", words(5)), present=[c["speaker_key"] for c in cast]), {**modern(), "characters": cast})
