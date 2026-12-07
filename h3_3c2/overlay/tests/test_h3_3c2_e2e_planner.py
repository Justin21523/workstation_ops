"""Unit tests for H3-3c-2 dirty script sanitizer, auto scene registration, turn split, and ingest API."""

from __future__ import annotations

import json
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from h3_studio.core.config import AppSettings, get_settings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Episode,
    Project,
    PromptCharacter,
    PromptScene,
    Reference,
)
from h3_studio.db.session import create_database_engine
from h3_studio.domain.enums import ReferenceMediaType
from h3_studio.integrations.llm.protocol import LLMGenerationResponse
from h3_studio.main import create_app
from h3_studio.planning.script_ingestion import ScriptIngestionPlan
from h3_studio.planning.dirty_script_sanitizer import (
    sanitize_clip_payload,
    strip_and_route_dirty_turn,
)
from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.planning.h3_prompt_v3.turns import expand_spec


def _chars() -> list[dict[str, str]]:
    return [
        {
            "speaker_key": "s1",
            "character_id": "luca",
            "name": "Luca",
            "display_name": "Luca",
            "possessive": "his",
            "appearance": "brown curls",
            "marker": "blue plaid shirt",
            "appearance_status": "approved",
        },
        {
            "speaker_key": "s2",
            "character_id": "alberto",
            "name": "Alberto",
            "display_name": "Alberto",
            "possessive": "his",
            "appearance": "messy brown hair",
            "marker": "yellow tank top",
            "appearance_status": "approved",
        },
        {
            "speaker_key": "s3",
            "character_id": "marta_test",
            "name": "Marta",
            "display_name": "Marta",
            "possessive": "her",
            "appearance": "silver bun",
            "marker": "green apron",
            "appearance_status": "approved",
        },
    ]


def test_dirty_sanitizer_strips_stage_cues_routes_vocals_and_keeps_italian() -> None:
    schema_obj = ScriptIngestionPlan.model_json_schema()
    schema_txt = json.dumps(schema_obj)
    assert "maxLength" not in schema_txt and "minLength" not in schema_txt
    clip_req = schema_obj["$defs"]["ExtractedScriptClip"]["required"]
    assert "dialogue_turns" in clip_req and "intentional_vocal_events" in clip_req
    clean, vocals, perfs, actions = strip_and_route_dirty_turn(
        "(whispers nervously, looking over his shoulder) Are you sure? Silenzio, Bruno! *sighs*",
        speaker_name="Luca",
    )
    assert clean == "Are you sure? Silenzio, Bruno!"
    assert "(" not in clean and ")" not in clean and "*" not in clean
    assert vocals == ["Luca sighs after"]
    assert perfs == ["whispers nervously, looking over his shoulder"]
    assert actions == ["Luca is looking over his shoulder."]


def test_sanitize_clip_payload_filters_narrator_and_keeps_long_monologue_splittable() -> None:
    long_monologue = (
        "(stepping closer, voice dropping to a serious tone) "
        "We came to this country with nothing. Absolutely nothing. My hands were empty. "
        "But I had something they could keep—this fire inside, this refusal to yield. "
        "Now they want to take even that, and I stand tall right here tonight."
    )
    payload = {
        "purpose": "Confront tension.",
        "story_intent": "Alberto urges Luca to stand firm.",
        "camera": "Medium shot, static",
        "actions": "Luca stands beside Alberto.",
        "audio": "Distant harbor breeze.",
        "continuity": "Same warehouse light.",
        "ending_state": "Both face forward.",
        "dialogue_turns": [
            {"order": 1, "speaker_key": "Narrator", "text": "Rust-colored light filters through windows."},
            {"order": 2, "speaker_key": "Luca", "text": "*laughs* That was personal. Silenzio, Bruno!"},
            {"order": 3, "speaker_key": "Alberto", "text": long_monologue},
        ],
    }
    cleaned, audit = sanitize_clip_payload(payload, _chars())
    assert audit["dropped_narrator_turns"] == ["Rust-colored light filters through windows."]
    assert len(cleaned["dialogue_turns"]) == 2
    assert cleaned["dialogue_turns"][0]["speaker_key"] == "s1"
    assert cleaned["dialogue_turns"][0]["text"] == "That was personal. Silenzio, Bruno!"
    assert "Luca laughs" in cleaned["intentional_vocal_events"]
    assert "stepping closer" in cleaned["dialogue_turns"][1]["performance_intent"]
    assert "(" not in cleaned["dialogue_turns"][1]["text"]

    segments = expand_spec(cleaned, _chars(), "auto")
    assert len(segments) >= 3
    assert all(seg["estimated_frames"] <= 141 + 22 for seg in segments)
    assert all(len(seg["spec"]["dialogue_turns"]) >= 1 for seg in segments)


class _FakeProvider:
    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.model_id = "fake-planner"
        self.generation_defaults: dict[str, object] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None

    async def generate(self, request):
        return LLMGenerationResponse(content=json.dumps(self._payload), model="fake-planner")


def test_ingest_script_auto_registers_draft_scenes_splits_turns_and_marks_5_5_vs_start(tmp_path) -> None:
    settings = AppSettings(project_root=tmp_path, database_filename="ingest.db", environment="test")
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)

    async def no_startup(_app):
        return None

    app = create_app(settings, startup_recovery=no_startup)

    plan_payload = {
        "episode_title": "Bottle at the Cove",
        "summary": "Boys find a bottle at the cove and run to Marta's kitchen.",
        "scenes": [
            {
                "scene_id": "seaside_breakwater_sunset",
                "title": "Seaside Breakwater",
                "location": "A stone seaside breakwater jutting into a calm glowing harbor",
                "time_of_day": "sunset",
                "lighting": "warm golden orange sunset light",
                "landmarks": "weathered stone blocks and moored wooden skiffs",
                "ambience": "gentle waves lapping softly against wet stones",
                "participants": ["s1", "s2"],
            },
            {
                "scene_id": "farmhouse_kitchen_evening",
                "title": "Marta's Kitchen",
                "location": "A warm rustic farmhouse kitchen with a flour-dusted wooden table",
                "time_of_day": "evening",
                "lighting": "amber lantern light through tall windows",
                "landmarks": "copper pans hanging along plaster walls",
                "ambience": "warm hearth crackle and distant crickets outside",
                "participants": ["s1", "s2", "s3"],
            },
        ],
        "clips": [
            {
                "scene_id": "seaside_breakwater_sunset",
                "purpose": "Boys examine a sealed bottle.",
                "story_intent": "Alberto urges Luca to stay calm.",
                "camera": "Medium two-shot",
                "actions": "Luca holds the bottle tightly.",
                "audio": "Soft surf along the stones.",
                "continuity": "Warm sunset glow holds.",
                "ending_state": "Both boys face each other holding the map.",
                "present_subject_keys": ["s1", "s2"],
                "dialogue_turns": [
                    {"speaker_key": "Narrator", "text": "The sunset fades over the harbor rocks."},
                    {"speaker_key": "s1", "text": "(whispers nervously, looking over his shoulder) Silenzio, Bruno!"},
                    {"speaker_key": "s2", "text": "*laughs* Relax, Luca!"},
                ],
                "intentional_vocal_events": [],
                "narration_notes": ["The sunset fades over the harbor rocks."],
            },
            {
                "scene_id": "farmhouse_kitchen_evening",
                "purpose": "Marta inspects the map in the kitchen.",
                "story_intent": "Marta reveals the island secret.",
                "camera": "Medium shot",
                "actions": "Marta wipes flour from her hands onto her apron.",
                "audio": "Warm kitchen kettle hum.",
                "continuity": "Indoor lantern illumination.",
                "ending_state": "All three stand around the kitchen table.",
                "present_subject_keys": ["s1", "s2", "s3"],
                "dialogue_turns": [
                    {"speaker_key": "s3", "text": "(smiling warmly) Where did you find this old map?"},
                ],
                "intentional_vocal_events": [],
                "narration_notes": [],
            },
        ],
    }

    with TestClient(app) as client:
        with app.state.session_factory() as session:
            proj = Project(name="E2E Project", slug="e2e-proj")
            session.add(proj)
            session.flush()
            refs = {}
            for key in ("p1", "p2", "p3", "a1", "a2", "a3"):
                media_type = ReferenceMediaType.IMAGE if key.startswith("p") else ReferenceMediaType.AUDIO
                r = Reference(
                    project_id=proj.id,
                    key=f"ref_{key}",
                    media_type=media_type,
                    source_uri=f"refs/{key}.bin",
                    managed_path=f"refs/{key}.bin",
                    checksum="0" * 64,
                    version=1,
                )
                session.add(r)
                refs[key] = r
            session.flush()
            for sk, cid, name, poss, pk, ak in (
                ("s1", "luca", "Luca", "his", "p1", "a1"),
                ("s2", "alberto", "Alberto", "his", "p2", "a2"),
                ("s3", "marta_test", "Marta", "her", "p3", "a3"),
            ):
                session.add(
                    PromptCharacter(
                        project_id=proj.id,
                        speaker_key=sk,
                        character_id=cid,
                        display_name=name,
                        possessive=poss,
                        appearance_text=f"{name} portrait",
                        identity_marker=f"{name} clothes",
                        appearance_status="approved",
                        picture_reference_id=refs[pk].id,
                        derived_audio_reference_id=refs[ak].id,
                    )
                )
            ep = Episode(project_id=proj.id, episode_number=1, title="Test E2E")
            session.add(ep)
            session.commit()
            proj_id, ep_id = str(proj.id), str(ep.id)

        with (
            patch("h3_studio.api.routes.planning._active_llm_provider", return_value=_FakeProvider(plan_payload)),
            patch("h3_studio.planning.h3_prompt_v3.apply._audio_seconds", return_value=4.0),
        ):
            resp = client.post(
                f"/api/v1/planning/episodes/{ep_id}/ingest-script",
                json={"raw_script": "dummy script", "dry_run": True},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()

        assert body["validation"]["schema_valid"] is True
        assert body["validation"]["compiler_valid"] is True, body["validation"]
        assert body["validation"]["flat_keys_valid"] is True, body["validation"]
        assert body["extracted_scenes_count"] == 2
        assert all(sc["status"] == "draft" for sc in body["registered_scenes"])
        clips = body["clips"]
        assert len(clips) == 3
        # Clip 1 starts Scene 1 -> START; Clip 2 stays Scene 1 -> SPEAKER_FIX 5/5; Clip 3 crosses to Scene 2 -> START
        assert clips[0]["workflow_role"] == "START"
        assert clips[1]["scene_id"] == clips[0]["scene_id"]
        assert clips[1]["workflow_role"] == "SPEAKER_FIX"
        assert clips[1]["context_frames"] == 5
        assert clips[2]["scene_id"] != clips[1]["scene_id"]
        assert clips[2]["workflow_role"] == "START"
        assert "Silenzio, Bruno!" in clips[0]["compiled_prompt"]
        assert "(whispers nervously" not in clips[0]["compiled_prompt"]
        assert "Alberto laughs" in clips[1]["intentional_vocal_events"]

        reg = client.get(f"/api/v1/projects/{proj_id}/prompt-registry").json()
        assert {s["scene_id"]: s["status"] for s in reg["scenes"]} == {
            "seaside_breakwater_sunset": "draft",
            "farmhouse_kitchen_evening": "draft",
        }
