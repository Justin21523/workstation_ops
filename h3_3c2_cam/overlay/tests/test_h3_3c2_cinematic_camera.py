"""Unit tests for H3-3c-2 Phase 2A+: cinematic camera grammar, cross-scene breathing/transitions, Beat budget."""

from __future__ import annotations

import asyncio
import copy
import json
import subprocess
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from h3_studio.db.base import Base
from h3_studio.db.models import Beat, Episode, Project, PromptCharacter, Reference
from h3_studio.domain.enums import ReferenceMediaType, SceneTransitionMode
from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31
from h3_studio.planning.h3_prompt_v3.compiler import (
    HEAD,
    NEW_SCENE_HEAD,
    COMPILER_VERSION,
    compile_v31,
)
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.schemas import ClipSpec, SpeakerBinding
from h3_studio.planning.script_ingestion import ingest_script_for_episode
from h3_studio.production import episode_assembly as assembly
from tests.test_h3_prompt_v31 import CAST, inputs, spec


@pytest.mark.parametrize(
    "shot_size,angle,move,expected_frame,expected_move",
    [
        ("wide", "eye_level", "push_in", "A wide shot frames", "pushes in"),
        ("medium_wide", "eye_level", "pull_out", "A medium wide shot frames", "pulls out"),
        ("medium", "eye_level", "pan_left", "A medium shot frames", "pans left"),
        ("medium", "eye_level", "pan_right", "A medium shot frames", "pans right"),
        ("medium_close_up", "eye_level", "tilt_up", "A medium close-up frames", "tilts up"),
        ("close_up", "eye_level", "tilt_down", "A close-up frames", "tilts down"),
        ("over_the_shoulder", "over_the_shoulder", "orbit_left", "An over-the-shoulder", "orbiting left"),
        ("medium", "low_angle", "orbit_right", "A low-angle medium shot frames", "orbiting right"),
        ("wide", "high_angle", "tracking", "A high-angle wide shot frames", "tracking shot"),
        ("medium", "eye_level", "gentle_handheld", "A medium shot frames", "handheld drift"),
        ("medium", "eye_level", "static", "A medium shot frames", "holds a static shot"),
    ],
)
def test_cinematic_camera_vocabulary_compiles_cleanly(
    shot_size: str, angle: str, move: str, expected_frame: str, expected_move: str
) -> None:
    s = spec(
        ("s1", "Let us look closely at the harbor entrance today."),
        present=["s1", "s2"],
        camera=f"{shot_size.replace('_', ' ')} {angle.replace('_', ' ')} {move.replace('_', ' ')}",
        shot_size=shot_size,
        camera_angle=angle,
        camera_movement=move,
    )
    out = compile_v31(s, inputs(compiler=COMPILER_VERSION))
    assert expected_frame in out["prompt"]
    assert expected_move in out["prompt"]
    assert check_v31(s, out) == []


def test_unlisted_dynamic_camera_movement_is_preserved_not_forced_static() -> None:
    s = spec(
        ("s1", "The crane rises gently above the stone wall."),
        present=["s1"],
        camera="The camera cranes smoothly upward along the sunlit facade.",
    )
    out = compile_v31(s, inputs(compiler=COMPILER_VERSION))
    assert "holds a static shot" not in out["prompt"]
    assert "cranes smoothly upward" in out["prompt"]
    assert check_v31(s, out) == []


def test_new_scene_reestablish_adds_visual_lead_and_extra_head_frames() -> None:
    s = spec(("s1", "Marta looks up as the kitchen door swings open."), present=["s1", "s3"])
    base = compile_v31(s, inputs(compiler=COMPILER_VERSION, mode="START"))
    reest = compile_v31(
        s,
        inputs(
            compiler=COMPILER_VERSION,
            mode="START",
            transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH.value,
        ),
    )
    assert NEW_SCENE_HEAD > HEAD
    assert reest["content_seconds"] >= round(base["content_seconds"] + (NEW_SCENE_HEAD - HEAD) - 1e-3, 3)
    assert reest["prompt"].index("calmly takes a moment") < reest["prompt"].index("<d>")
    assert check_v31(s, reest) == []


def test_cross_scene_breathing_and_transition_styles_preserved_against_tighten() -> None:
    def _clip_item(idx: int, dur: float, sp_in: float, sp_out: float, spk: str, tr_mode: str, tstyle: str | None = None):
        item = {
            "clip_index": idx,
            "duration_sec": dur,
            "workflow_mode": "START" if tr_mode == "NEW_SCENE_REESTABLISH" else "CONTINUE",
            "scene_transition_mode": tr_mode,
            "transition_style": tstyle,
            "speech": {"in": sp_in, "out": sp_out, "first": spk, "last": spk, "words": []},
            "trim": {
                "start_sec": round(max(0.0, sp_in - 0.15), 3),
                "end_sec": round(min(dur, sp_out + 0.35), 3),
                "removed_head_sec": round(max(0.0, sp_in - 0.15), 3),
                "removed_tail_sec": round(max(0.0, dur - min(dur, sp_out + 0.35)), 3),
            },
        }
        return item

    # Clip 1 -> Clip 2 (same scene continue, tighten applies), then Clip 2 -> Clip 3 (cross scene fade_black)
    c1 = _clip_item(1, 5.0, 0.45, 3.0, "s1", "NEW_SCENE_REESTABLISH", "fade_black")
    c2 = _clip_item(2, 5.0, 0.50, 3.2, "s2", "SAME_SCENE_CONTINUATION")
    c3 = _clip_item(3, 5.0, 0.40, 3.0, "s3", "NEW_SCENE_REESTABLISH", "fade_black")  # speech_in < 0.65 -> keep 0.0
    c4 = _clip_item(4, 5.0, 1.40, 3.5, "s1", "NEW_SCENE_REESTABLISH", "dissolve")    # speech_in > 0.90 -> 1.40 - 0.80 = 0.60
    media = [c1, c2, c3, c4]
    assembly._tighten_speaker_changes(media, 0.25)
    assembly._apply_cross_scene_breathing(media)

    assert c1["trim"]["start_sec"] == 0.0
    # Cross-scene exit on c2 and c3 must linger >= 0.45s past speech_out
    assert c2["trim"]["end_sec"] - 3.2 >= 0.45
    assert c3["trim"]["end_sec"] - 3.0 >= 0.45
    # Cross-scene entry on c3 (raw speech_in=0.40s < 0.65s) must stay from 0.0s!
    assert c3["trim"]["start_sec"] == 0.0
    assert c3["transition_from_prev"] == "fade_black"
    # Cross-scene entry on c4 (raw speech_in=1.40s) preserves 0.80s buffer (0.65-0.90s range)
    assert 0.65 <= (1.40 - c4["trim"]["start_sec"]) <= 0.90
    assert c4["transition_from_prev"] == "dissolve"


def _make_colored_clip(path, *, dur: float, color: str, freq: int) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s=736x416:r=24:d={dur}",
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={dur}",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2",
            str(path),
        ],
        check=True,
    )


def test_fade_black_dissolve_and_hard_cut_export_preserve_exact_av_sync(tmp_path) -> None:
    p1 = tmp_path / "c1.mp4"
    p2 = tmp_path / "c2.mp4"
    p3 = tmp_path / "c3.mp4"
    p4 = tmp_path / "c4.mp4"
    _make_colored_clip(p1, dur=2.0, color="navy", freq=320)
    _make_colored_clip(p2, dur=2.0, color="darkgreen", freq=440)
    _make_colored_clip(p3, dur=2.0, color="maroon", freq=520)
    _make_colored_clip(p4, dur=2.0, color="purple", freq=640)

    media = [
        {"clip_index": 1, "path": str(p1), "duration_sec": 2.0, "level_clips": True, "workflow_mode": "START", "scene_transition_mode": "NEW_SCENE_REESTABLISH", "trim": {"start_sec": 0.0, "end_sec": 2.0}},
        {"clip_index": 2, "path": str(p2), "duration_sec": 2.0, "level_clips": True, "workflow_mode": "START", "scene_transition_mode": "NEW_SCENE_REESTABLISH", "transition_style": "fade_black", "trim": {"start_sec": 0.0, "end_sec": 2.0}},
        {"clip_index": 3, "path": str(p3), "duration_sec": 2.0, "level_clips": True, "workflow_mode": "START", "scene_transition_mode": "NEW_SCENE_REESTABLISH", "transition_style": "dissolve", "trim": {"start_sec": 0.0, "end_sec": 2.0}},
        {"clip_index": 4, "path": str(p4), "duration_sec": 2.0, "level_clips": True, "workflow_mode": "START", "scene_transition_mode": "NEW_SCENE_REESTABLISH", "transition_style": "hard_cut", "trim": {"start_sec": 0.0, "end_sec": 2.0}},
    ]
    assembly._apply_cross_scene_breathing(media)
    settings = SimpleNamespace(resolved_episode_export_root=tmp_path / "exports")
    ep = SimpleNamespace(episode_number=99)
    out, _ = assembly._export(settings, ep, {"media": media}, "PREVIEW", uuid.uuid4())
    probe = assembly._probe(out)
    vs = next(s for s in probe["streams"] if s["codec_type"] == "video")
    aus = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    av_diff_ms = abs(float(vs["duration"]) - float(aus["duration"])) * 1000.0
    assert av_diff_ms <= 15.0, f"A/V sync drifted: {av_diff_ms} ms"
    black_events = assembly._filter_events(out, "blackdetect", "d=0.10:pix_th=0.10")
    assert black_events, "expected fade_black interval to produce detectable black transition frames"


def test_beat_max_clip_budget_auto_expands_and_switch_off_unchanged(tmp_path) -> None:
    # ClipSpec backward compat: omitting new optional fields omits them cleanly from serialized dict
    legacy_spec = ClipSpec(
        purpose="p", story_intent="s", style="st", continuity="c", camera="Medium two-shot",
        actions="They talk.", audio="Waves.", ending_state="They pause.",
        bindings=(SpeakerBinding(entity_key="luca", subject_key="luca", character_label="Luca", speaker_key="s1", subject_index=1, picture_slot_indexes=(1,), audio_slot_index=1),),
    )
    dumped = legacy_spec.model_dump(mode="json")
    assert all(k not in dumped for k in ("shot_size", "camera_angle", "camera_movement", "transition_style"))

    engine = create_engine(f"sqlite:///{tmp_path}/ingest.db")
    Base.metadata.create_all(engine)

    class _FakeService:
        async def propose_structured(self, schema, context, *, instruction, max_tokens=8192):
            return {
                "episode_title": "Long Beat Budget Test",
                "summary": "Check auto max_clip_budget expansion.",
                "scenes": [
                    {
                        "scene_id": "harbor_pier",
                        "title": "Harbor Pier",
                        "location": "Stone harbor pier by the sea",
                        "time_of_day": "Late afternoon",
                        "lighting": "Warm sunlight",
                        "landmarks": "Wooden boats",
                        "ambience": "Waves and gulls.",
                        "participants": ["s1", "s2"],
                    }
                ],
                "clips": [
                    {
                        "scene_id": "harbor_pier",
                        "purpose": f"Turn {i}",
                        "story_intent": "Banter.",
                        "camera": "Medium wide shot, the camera pushes in smoothly.",
                        "shot_size": ["wide", "medium_wide", "medium_close_up", "close_up", "over_the_shoulder"][i % 5],
                        "camera_angle": ["eye_level", "low_angle", "high_angle", "over_the_shoulder"][i % 4],
                        "camera_movement": ["push_in", "pull_out", "orbit_left", "tracking", "pan_right"][i % 5],
                        "transition_style": "fade_black",
                        "actions": f"Unique gesture number {i} on the wooden quay.",
                        "audio": "Waves gently lap the pier.",
                        "continuity": "Preserve sunlit stones.",
                        "ending_state": "Characters pause briefly.",
                        "present_subject_keys": ["s1", "s2"],
                        "dialogue_turns": [{"speaker_key": "s1" if i % 2 == 0 else "s2", "text": f"Line {i} stays crystal clear today."}],
                        "intentional_vocal_events": [],
                        "narration_notes": [],
                    }
                    for i in range(10)
                ],
            }

    with Session(engine) as session:
        proj = Project(slug="p-budget", name="Budget", settings_json={})
        session.add(proj)
        session.flush()
        refs = {}
        for key in ("p1", "p2", "a1", "a2"):
            mtype = ReferenceMediaType.IMAGE if key.startswith("p") else ReferenceMediaType.AUDIO
            r = Reference(
                project_id=proj.id, key=f"ref_{key}", media_type=mtype,
                source_uri=f"refs/{key}.bin", managed_path=f"refs/{key}.bin", checksum="0" * 64, version=1,
            )
            session.add(r)
            refs[key] = r
        session.flush()
        ep = Episode(project_id=proj.id, episode_number=1, title="Test")
        session.add(ep)
        session.flush()
        for sk, nm, pk, ak in [("s1", "Luca", "p1", "a1"), ("s2", "Alberto", "p2", "a2")]:
            session.add(PromptCharacter(
                project_id=proj.id, character_id=nm.lower(), speaker_key=sk,
                display_name=nm, identity_marker=nm, possessive="his", appearance_text=nm,
                appearance_status="approved", picture_reference_id=refs[pk].id, derived_audio_reference_id=refs[ak].id,
            ))
        session.commit()

        # maybe_apply_v31 with switch off does not touch non-existent clip
        req = SimpleNamespace(clip_id=uuid.uuid4())
        assert maybe_apply_v31(session, req) is req

        # Patch compile_checked & build_inputs minimally via monkeypatch-free inline shim?
        # Here dry_run still runs compile_checked so give voice refs not needed when mocked: check budget directly after mocking build_inputs
        import h3_studio.planning.script_ingestion as si
        orig_bi, orig_cc = si.build_inputs, si.compile_checked
        si.build_inputs = lambda *a, **kw: ({
            "characters": [
                {"character_id": "luca", "speaker_key": "s1", "name": "Luca", "possessive": "his", "appearance": "boy", "marker": "Luca"},
                {"character_id": "alberto", "speaker_key": "s2", "name": "Alberto", "possessive": "his", "appearance": "boy", "marker": "Alberto"},
            ],
            "scene": {"scene_id": "harbor_pier", "location": "Stone harbor pier", "people_policy": "cast_only", "ambience": "Waves."},
            "mode": kw.get("mode", "START"),
            "planned_frames": 124,
            "context_frames": 5,
            "voice_seconds": {"s1": 5.0, "s2": 5.0},
            "compiler": "r5-v3.4",
        }, {}, {})
        si.compile_checked = lambda sp, inp: compile_v31(sp, inp)
        try:
            res = asyncio.run(ingest_script_for_episode(session, ep, _FakeService(), raw_script="x", dry_run=True))
        finally:
            si.build_inputs, si.compile_checked = orig_bi, orig_cc

        assert res["expanded_clips_count"] == 10
        beat = session.scalar(select(Beat))
        assert beat is not None and beat.max_clip_budget >= 12


def test_default_director_plan_recognizes_handheld_drift_without_static_contradiction() -> None:
    from h3_studio.production.director import default_director_plan, director_prose

    prop = default_director_plan(
        visual_objective="Calm dock conversation.",
        continuity="Same light.",
        camera="Medium wide shot with a subtle gentle handheld drift along the harbor quay.",
    )
    assert prop.shot_intent.camera_movement == "HANDHELD_DRIFT"
    prose = director_prose(prop.shot_intent)
    assert "holds a static shot" not in prose
    assert "handheld drift" in prose

