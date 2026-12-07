"""Tests for H3-3c-1 multi-cast, camera motion, cut, and empty-plate scene support."""

from __future__ import annotations

from h3_studio.planning.h3_prompt_v3.compiler import V31Error, compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31

CAST3 = [
    {"character_id": "luca", "speaker_key": "s1", "name": "Luca", "possessive": "his",
     "appearance": "brown curly hair, pale blue plaid shirt", "marker": "the boy in the plaid shirt"},
    {"character_id": "alberto", "speaker_key": "s2", "name": "Alberto", "possessive": "his",
     "appearance": "brown cap, yellow tank top", "marker": "the boy in the yellow tank top"},
    {"character_id": "marta_test", "speaker_key": "s3", "name": "Marta", "possessive": "her",
     "appearance": "silver hair bun, round glasses, green apron", "marker": "the woman in the green apron"},
]

SCENE_CAST_WITH_PLATE = {
    "scene_id": "kitchen_night_test",
    "location": "a cozy rustic kitchen with a wooden table",
    "time_of_day": "night",
    "lighting": "warm hanging lamp",
    "landmarks": "",
    "ambience": "Quiet kitchen at night with soft cicadas outside.",
    "people_policy": "cast_only",
    "default_blocking": {},
}

EMPTY_SCENE = {**SCENE_CAST_WITH_PLATE, "scene_id": "harbor_empty", "people_policy": "empty"}


def _base_spec(**over):
    spec = {
        "purpose": "test",
        "story_intent": "test",
        "style": "Warm 3D feature animation look.",
        "continuity": "Continuous test framing.",
        "camera": "Medium group shot with slow push-in, subtle pan",
        "actions": "Characters listen attentively.",
        "audio": "Soft room tone.",
        "ending_state": "Characters remain calmly at rest.",
        "present_subject_keys": ["s1", "s2", "s3"],
        "dialogue_turns": [{"order": 1, "speaker_key": "s3", "text": "Don't worry, Silenzio, Bruno!"}],
        "intentional_vocal_events": ["Marta lets out a short laugh after"],
    }
    spec.update(over)
    return spec


def _inputs(scene=SCENE_CAST_WITH_PLATE, **over):
    inp = {
        "characters": CAST3,
        "scene": scene,
        "mode": "START",
        "compiler": "r5-v3.4",
        "planned_frames": 124,
        "context_frames": 22,
        "settings": {"lead_style": "budget", "empty_style": "positive", "allow_multi_voice": False},
        "voice_seconds": {"s1": 6.0, "s2": 6.0, "s3": 8.4},
    }
    inp.update(over)
    return inp


def test_camera_push_in_subtle_pan_and_three_cast_silenzio_vocal():
    compiled = compile_v31(_base_spec(shot_plan="cut"), _inputs())
    assert check_v31(_base_spec(shot_plan="cut"), compiled) == []
    prompt = compiled["prompt"]
    assert "pushes in with small amplitude at slow speed" in prompt
    assert "pans at slow speed" in prompt
    assert "The camera cuts cleanly into this framing." in prompt
    assert "<Picture 1>" in prompt and "<Picture 2>" in prompt and "<Picture 3>" in prompt
    assert "<Audio 1>" in prompt
    assert "Silenzio, Bruno!" in prompt
    assert "wordless laugh" in prompt
    # s3 spoke first -> s3 is Subject 1, Picture 1, Audio 1; s1/s2 are Subjects 2 and 3
    refs = {b["speaker_key"]: b["ref_image_input"] for b in compiled["bindings"]}
    assert refs == {"s3": "ref_images.ref_image_0", "s1": "ref_images.ref_image_1", "s2": "ref_images.ref_image_2"}


def test_empty_plate_allowed_in_cast_only_scene_when_no_subjects_and_empty_policy_still_blocks_dialogue():
    empty_spec = _base_spec(
        present_subject_keys=[],
        bindings=[{"speaker_key": "s1", "subject_index": 1, "character_label": "luca"}],
        dialogue_turns=[],
        intentional_vocal_events=[],
        camera="Wide establishing shot",
        actions="Moonlight rests across the wooden table.",
        ending_state="The empty kitchen holds steady.",
        shot_plan=None,
    )
    compiled = compile_v31(
        empty_spec,
        _inputs(empty_plate={"reference_id": "162fcd27-1dbb-44de-aefa-0dac2a3ff19d", "checksum": "abc"}),
    )
    assert compiled["empty_plate"] is True
    assert compiled["empty_scene"] is True
    assert check_v31(empty_spec, compiled) == []

    try:
        compile_v31(_base_spec(), _inputs(scene=EMPTY_SCENE))
    except V31Error as exc:
        assert exc.code == "SCENE_PEOPLE_POLICY_CONFLICT"
    else:
        raise AssertionError("Expected SCENE_PEOPLE_POLICY_CONFLICT on people_policy=empty with dialogue")
