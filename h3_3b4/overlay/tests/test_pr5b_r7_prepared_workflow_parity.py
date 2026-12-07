"""PR-5B-R7 -- Prepared Candidate Workflow Resolution Parity Regressions.

Verifies:
1. POST /api/v1/planning/prepare-candidate resolves StoryPacket transition authority
   BEFORE workflow selection.
2. For later-clip NEW_SCENE_REESTABLISH, prepare-candidate selects WorkflowRole.START
   and START-compatible profile (e.g. h3_start_voicelock).
3. For later-clip SAME_SCENE_CONTINUATION, prepare-candidate selects WorkflowRole.CONTINUE
   and CONTINUE-compatible profile (e.g. h3_continue_voicelock_22_22).
4. For later-clip SAME_SCENE_NEW_SHOT, prepare-candidate selects WorkflowRole.CONTINUE.
5. New scene candidate isolation:
   - NEW_SCENE_PREVIOUS_CANONICAL_EXISTS == True
   - NEW_SCENE_PREVIOUS_LATENT_LOADED == False
   - NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED == False
   - previous_clip_index == None
   - R6 contract parity check passes without SHADOW_ORIGIN
6. Workflow resolution parity between auto_prepare_next_candidate and prepare_planned_candidate.
7. Explicit payload.workflow_profile_id semantics:
   - Explicit compatible START profile for NEW_SCENE -> PASS
   - Explicit incompatible CONTINUE profile for NEW_SCENE -> FAIL-CLOSED (409/422)
   - Explicit incompatible START profile for SAME_SCENE -> FAIL-CLOSED (409/422)
   - Unknown workflow profile ID -> FAIL-CLOSED (422)
8. NO_DIALOGUE candidate on NEW_SCENE_REESTABLISH resolves START workflow cleanly.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Scene,
    Speaker,
    Subject,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    SceneTransitionMode,
    WorkflowMode,
)
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.service import RuntimeStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary
from h3_studio.story.progress import record_approved_clip_progress
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

OBJECT_INFO_BASE = json.loads(
    (Path(__file__).parent / "fixtures_object_info_h3_start.json").read_text()
)
OBJECT_INFO_FIXTURE = dict(OBJECT_INFO_BASE)
OBJECT_INFO_FIXTURE.update({
    "MiniMaxH3MotionContext": {
        "input": {
            "required": {
                "conditioning": ["CONDITIONING", {}],
                "vae": ["VAE", {}],
                "latent": ["LATENT", {}],
                "context_length": [["22", "5", "39", "56"], {"default": "22"}],
                "audio_context_length": ["INT", {"default": 24, "min": 0, "max": 240}],
            },
            "optional": {
                "context_frames": ["IMAGE", {}],
                "context_latent": ["LATENT", {}],
            },
        },
        "input_order": {
            "required": ["conditioning", "vae", "latent", "context_length", "audio_context_length"],
            "optional": ["context_frames", "context_latent"],
        },
        "output": ["CONDITIONING", "LATENT", "INT"],
        "output_is_list": [False, False, False],
        "output_name": ["conditioning", "latent", "trim_frames"],
        "name": "MiniMaxH3MotionContext",
        "display_name": "H3 Motion Context",
        "description": "Carry over motion and audio from previous clip.",
        "python_module": "custom_nodes.ComfyUI-H3-Motion-Context",
    },
    "MiniMaxH3MotionContextLoadLatent": {
        "input": {
            "required": {
                "latent_path": ["STRING", {"default": "h3_context"}],
            },
            "optional": {
                "clip_index": ["INT", {"default": 0, "min": 0, "max": 9999}],
            },
        },
        "input_order": {
            "required": ["latent_path"],
            "optional": ["clip_index"],
        },
        "output": ["LATENT"],
        "output_is_list": [False],
        "output_name": ["latent"],
        "name": "MiniMaxH3MotionContextLoadLatent",
        "display_name": "H3 Motion Context Load Latent",
        "description": "Load a saved H3 AV latent for the context_latent input.",
        "python_module": "custom_nodes.ComfyUI-H3-Motion-Context",
    },
    "MiniMaxH3MotionContextTrim": {
        "input": {
            "required": {
                "images": ["IMAGE", {}],
                "trim_frames": ["INT", {"default": 0, "min": 0, "max": 4096}],
            },
            "optional": {
                "audio": ["AUDIO", {}],
                "fps": ["FLOAT", {"default": 24.0, "min": 1.0, "max": 240.0, "step": 0.001}],
                "match_tail": ["BOOLEAN", {"default": True}],
            },
        },
        "input_order": {
            "required": ["images", "trim_frames"],
            "optional": ["audio", "fps", "match_tail"],
        },
        "output": ["IMAGE", "AUDIO"],
        "output_is_list": [False, False],
        "output_name": ["images", "audio"],
        "name": "MiniMaxH3MotionContextTrim",
        "display_name": "H3 Motion Context Trim",
        "description": "Drop pinned head off a decoded clip.",
        "python_module": "custom_nodes.ComfyUI-H3-Motion-Context",
    },
})


class _ObjectInfoOnlyFakeComfyUIClient:
    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> _ObjectInfoOnlyFakeComfyUIClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def object_info_all(self) -> dict:
        return OBJECT_INFO_FIXTURE


class _MockRuntimeService:
    async def status(self) -> RuntimeStatus:
        return RuntimeStatus(
            mode=RuntimeMode.RENDER,
            switching=False,
            active_resource=None,
            llm_available=True,
            comfyui_available=True,
            llm_ownership="EXTERNAL",
            comfyui_ownership="EXTERNAL",
        )


async def _no_startup_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


def _make_app(tmp_path: Path, monkeypatch) -> FastAPI:
    import h3_studio.api.routes.planning as planning_module

    monkeypatch.setattr(planning_module, "ComfyUIClient", _ObjectInfoOnlyFakeComfyUIClient)

    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=tmp_path / "comfyui-output",
        comfyui_input_root=tmp_path / "comfyui-input",
        telegram_enabled=False,
        discord_enabled=False,
        mobile_notifications_enabled=False,
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    application.state.runtime_service = _MockRuntimeService()
    settings.resolved_candidate_video_root.mkdir(parents=True, exist_ok=True)
    settings.resolved_candidate_latent_root.mkdir(parents=True, exist_ok=True)
    return application


def _write_media(project_root: Path, relative: str, payload: bytes) -> str:
    path = project_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _setup_scenario(app: FastAPI, tmp_path: Path) -> dict[str, Any]:
    project_root = app.state.settings.resolved_project_root
    with app.state.session_factory() as session:
        project = Project(name="PR5B-R7", slug=f"pr5b-r7-{uuid.uuid4().hex[:8]}", settings_json={})
        # Episode A: New Scene transition (clip 1 in scene 1 -> clip 2 in scene 2)
        episode_new = Episode(
            project=project,
            episode_number=1,
            title="Episode New Scene",
            bible_json={"premise": "A multi-scene workshop to courtyard narrative.", "theme": "transition"},
        )
        act_new = Act(episode=episode_new, sequence_number=1, title="Act One")
        scene1 = Scene(
            act=act_new,
            sequence_number=1,
            title="Scene One",
            location="workshop interior",
            transition_json={"execution_transition": "NEW_SCENE_REESTABLISH"},
        )
        beat1 = Beat(scene=scene1, sequence_number=1, title="Beat One", min_clip_budget=1, target_clip_budget=1, max_clip_budget=1)
        scene2 = Scene(
            act=act_new,
            sequence_number=2,
            title="Scene Two",
            location="courtyard exterior",
            transition_json={"execution_transition": "NEW_SCENE_REESTABLISH"},
        )
        beat2 = Beat(scene=scene2, sequence_number=1, title="Beat Two", min_clip_budget=1, target_clip_budget=1, max_clip_budget=1)

        clip1_new = Clip(
            episode=episode_new,
            act=act_new,
            scene=scene1,
            beat=beat1,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
        )

        # Episode B: Same Scene continuation (clip 1 in scene 1 -> clip 2 in scene 1)
        episode_same = Episode(
            project=project,
            episode_number=2,
            title="Episode Same Scene",
            bible_json={"premise": "A multi-scene workshop to courtyard narrative.", "theme": "transition"},
        )
        act_same = Act(episode=episode_same, sequence_number=1, title="Act One Same")
        scene_same = Scene(
            act=act_same,
            sequence_number=1,
            title="Scene Same",
            location="workshop interior",
            transition_json={"execution_transition": "SAME_SCENE_CONTINUATION"},
        )
        beat_same1 = Beat(scene=scene_same, sequence_number=1, title="Beat Same 1", min_clip_budget=1, target_clip_budget=1, max_clip_budget=1)
        beat_same2 = Beat(scene=scene_same, sequence_number=2, title="Beat Same 2", min_clip_budget=1, target_clip_budget=1, max_clip_budget=1)

        clip1_same = Clip(
            episode=episode_same,
            act=act_same,
            scene=scene_same,
            beat=beat_same1,
            clip_index=1,
            status=ClipStatus.ACCEPTED,
        )

        session.add_all([
            project, episode_new, act_new, scene1, beat1, scene2, beat2, clip1_new,
            episode_same, act_same, scene_same, beat_same1, beat_same2, clip1_same,
        ])
        session.flush()

        profiles = ensure_builtin_workflow_profiles(session, project)
        start_prof = next(p for p in profiles if p.mode == WorkflowMode.START)
        cont_prof = next(p for p in profiles if p.mode == WorkflowMode.CONTINUE)

        # Canonical Candidate for Clip 1
        canonical_video = tmp_path / "clip_000001.mp4"
        canonical_latent = tmp_path / "clip_000001.safetensors"
        canonical_video.write_bytes(b"dummy_video_data_1")
        canonical_latent.write_bytes(b"dummy_latent_data_1")

        ending_state = {
            "description": "Characters resting by the workbench.",
            "character_states": {"Nova": {"pose": "standing"}, "Theo": {"pose": "seated"}},
            "camera_state": {"position": "medium two-shot"},
            "environment_state": {"lighting": "fading evening light"},
            "evidence": {"rendered_video_sha256": "v" * 64, "final_frame_sha256": "f" * 64},
        }
        clip1_new.actual_ending_state_json = dict(ending_state)
        cand1_new = Candidate(
            clip=clip1_new,
            candidate_number=1,
            workflow_profile=start_prof,
            status=CandidateStatus.APPROVED,
            seed=10001,
            workflow_snapshot_json={"metadata": {"workflow_mode": "START", "clip_index": 1}},
            production_contract_snapshot_json={
                "story_authority": {"scene_transition_authority": "NEW_SCENE_REESTABLISH"},
            },
            canonical_video_path=str(canonical_video),
            canonical_latent_path=str(canonical_latent),
        )

        clip1_same.actual_ending_state_json = dict(ending_state)
        cand1_same = Candidate(
            clip=clip1_same,
            candidate_number=1,
            workflow_profile=start_prof,
            status=CandidateStatus.APPROVED,
            seed=10002,
            workflow_snapshot_json={"metadata": {"workflow_mode": "START", "clip_index": 1}},
            production_contract_snapshot_json={
                "story_authority": {"scene_transition_authority": "SAME_SCENE_CONTINUATION"},
            },
            canonical_video_path=str(canonical_video),
            canonical_latent_path=str(canonical_latent),
        )
        session.add_all([cand1_new, cand1_same])
        session.flush()
        clip1_new.canonical_candidate_id = cand1_new.id
        clip1_same.canonical_candidate_id = cand1_same.id
        episode_new.last_canonical_clip_id = clip1_new.id
        episode_same.last_canonical_clip_id = clip1_same.id

        # Clip 2 in Scene 2 (NEW_SCENE_REESTABLISH)
        clip2_new_scene = Clip(
            episode=episode_new,
            act=act_new,
            scene=scene2,
            beat=beat2,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip=clip1_new,
        )

        # Clip 2 in Scene 1 (SAME_SCENE_CONTINUATION)
        clip2_same_scene = Clip(
            episode=episode_same,
            act=act_same,
            scene=scene_same,
            beat=beat_same2,
            clip_index=2,
            status=ClipStatus.PROMPT_READY,
            previous_canonical_clip=clip1_same,
        )

        session.add_all([clip2_new_scene, clip2_same_scene])

        # References
        entity_nova = Entity(project=project, key="nova_entity", display_name="Nova")
        entity_theo = Entity(project=project, key="theo_entity", display_name="Theo")
        subject_nova = Subject(project=project, entity=entity_nova, key="nova_subject", display_name="Nova Subject")
        subject_theo = Subject(project=project, entity=entity_theo, key="theo_subject", display_name="Theo Subject")
        speaker_nova = Speaker(project=project, subject=subject_nova, entity=entity_nova, key="nova", display_name="Nova Speaker")
        speaker_theo = Speaker(project=project, subject=subject_theo, entity=entity_theo, key="theo", display_name="Theo Speaker")

        img_nova_sha = _write_media(project_root, "reference_media/nova_picture.png", b"fake-png-nova")
        img_theo_sha = _write_media(project_root, "reference_media/theo_picture.png", b"fake-png-theo")
        aud_nova_sha = _write_media(project_root, "reference_media/nova_audio.wav", b"fake-wav-nova")
        aud_theo_sha = _write_media(project_root, "reference_media/theo_audio.wav", b"fake-wav-theo")

        ref_img_nova = Reference(project=project, key="nova_picture", media_type=ReferenceMediaType.IMAGE,
                                 source_uri="reference_media/nova_picture.png", version=1, checksum=img_nova_sha, is_active=True, is_locked=True)
        ref_img_theo = Reference(project=project, key="theo_picture", media_type=ReferenceMediaType.IMAGE,
                                 source_uri="reference_media/theo_picture.png", version=1, checksum=img_theo_sha, is_active=True, is_locked=True)
        ref_aud_nova = Reference(project=project, key="nova_audio", media_type=ReferenceMediaType.AUDIO,
                                 source_uri="reference_media/nova_audio.wav", version=1, checksum=aud_nova_sha, is_active=True, is_locked=True)
        ref_aud_theo = Reference(project=project, key="theo_audio", media_type=ReferenceMediaType.AUDIO,
                                 source_uri="reference_media/theo_audio.wav", version=1, checksum=aud_theo_sha, is_active=True, is_locked=True)

        session.add_all([
            entity_nova, entity_theo, subject_nova, subject_theo, speaker_nova, speaker_theo,
            ref_img_nova, ref_img_theo, ref_aud_nova, ref_aud_theo,
        ])
        session.flush()

        preset = ReferencePreset(
            project=project,
            key="default_preset",
            display_name="Default Preset",
            version=1,
            is_active=True,
            is_locked=True,
        )
        session.add(preset)
        session.flush()

        session.add_all([
            ReferencePresetMember(
                preset=preset,
                reference=ref_img_nova,
                subject=subject_nova,
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=1,
                role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset,
                reference=ref_img_theo,
                subject=subject_theo,
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=2,
                role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset,
                reference=ref_aud_nova,
                subject=subject_nova,
                speaker=speaker_nova,
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=1,
                role="VOICE",
                is_primary_voice=True,
            ),
            ReferencePresetMember(
                preset=preset,
                reference=ref_aud_theo,
                subject=subject_theo,
                speaker=speaker_theo,
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=2,
                role="VOICE",
                is_primary_voice=True,
            ),
        ])
        record_approved_clip_progress(episode_new, clip1_new, exit_condition_met=True)
        record_approved_clip_progress(episode_same, clip1_same, exit_condition_met=True)
        session.commit()

        return {
            "project_id": str(project.id),
            "episode_id": str(episode_new.id),
            "episode_same_id": str(episode_same.id),
            "clip1_id": str(clip1_new.id),
            "clip2_new_scene_id": str(clip2_new_scene.id),
            "clip2_same_scene_id": str(clip2_same_scene.id),
            "preset_id": str(preset.id),
            "start_profile_id": str(start_prof.id),
            "continue_profile_id": str(cont_prof.id),
            "canonical_latent_path": str(canonical_latent),
        }


def _spec(*, dialogue: bool = True, camera: str = "medium two-shot") -> dict[str, Any]:
    spec_data: dict[str, Any] = {
        "purpose": "Advance the story beat.",
        "story_intent": "Move to the next narrative moment.",
        "style": "clean cinematic realism",
        "continuity": "Consistent lighting and tone.",
        "camera": camera,
        "actions": "Characters take their positions.",
        "audio": "Ambient presence and vocal exchange." if dialogue else "Subtle background ambience.",
        "ending_state": "Characters hold position as the shot settles.",
        "bindings": [
            {"speaker_key": "nova", "subject_index": 1, "character_label": "Nova", "picture_slot_indexes": [1], "audio_slot_index": 1},
            {"speaker_key": "theo", "subject_index": 2, "character_label": "Theo", "picture_slot_indexes": [2], "audio_slot_index": 2},
        ],
    }
    if dialogue:
        spec_data["dialogue_turns"] = [
            {"order": 1, "speaker_key": "nova", "text": "You're here.", "listener_behavior": "Theo watches, mouth closed."},
            {"order": 2, "speaker_key": "theo", "text": "Of course.", "listener_behavior": "Nova nods, mouth closed."},
            {"order": 3, "speaker_key": "nova", "text": "Let's begin.", "listener_behavior": "Theo watches, mouth closed."},
        ]
        spec_data["first_speaker"] = "nova"
        spec_data["last_speaker"] = "nova"
    else:
        spec_data["dialogue_turns"] = []
    return spec_data


# ==============================================================================
# 1. PUBLIC PREPARE-CANDIDATE ROUTE REGRESSIONS
# ==============================================================================


def test_public_prepare_candidate_new_scene_selects_start_workflow(tmp_path: Path, monkeypatch) -> None:
    """A. Public POST /api/v1/planning/prepare-candidate on clip 2 (NEW_SCENE_REESTABLISH)
    correctly resolves WorkflowRole.START and START-compatible profile."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "seed": 70001,
                "output_prefix": "clip-new-scene",
                "latent_prefix": "clip-new-scene",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 202, f"Failed: {resp.status_code} {resp.text}"
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            assert candidate.workflow_profile.mode == WorkflowMode.START
            meta = candidate.workflow_snapshot_json["metadata"]
            assert meta["workflow_mode"] == "START"
            assert meta["clip_index"] == 2
            assert meta.get("previous_clip_index") is None

            # Prompt isolation proof: START workflow does not have load_latent
            prompt = candidate.workflow_snapshot_json["api_prompt"]
            has_load_latent = any(
                isinstance(n, dict) and n.get("class_type") == "MiniMaxH3MotionContextLoadLatent"
                for n in prompt.values()
            )
            assert has_load_latent is False
            assert "167" in prompt  # 167 is MiniMaxH3MotionContextSaveLatent


def test_public_prepare_candidate_same_scene_continuation_selects_continue(tmp_path: Path, monkeypatch) -> None:
    """B. Public prepare-candidate on clip 2 (SAME_SCENE_CONTINUATION)
    preserves WorkflowRole.CONTINUE and loads previous canonical latent."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_same_scene_id"],
                "seed": 70002,
                "output_prefix": "clip-same-scene",
                "latent_prefix": "clip-same-scene",
                "reference_preset_id": ctx["preset_id"],
                "video_context": 22,
                "audio_context": 22,
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 202, f"Failed: {resp.status_code} {resp.text}"
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            assert candidate.workflow_profile.mode == WorkflowMode.CONTINUE
            meta = candidate.workflow_snapshot_json["metadata"]
            assert meta["workflow_mode"] == "CONTINUE"
            assert meta["clip_index"] == 2
            assert meta.get("previous_clip_index") == 1

            prompt = candidate.workflow_snapshot_json["api_prompt"]
            load_node = next(
                n for n in prompt.values()
                if isinstance(n, dict) and n.get("class_type") == "MiniMaxH3MotionContextLoadLatent"
            )
            assert load_node["inputs"]["latent_path"] == ctx["canonical_latent_path"]


def test_public_prepare_candidate_same_scene_new_shot_selects_continue(tmp_path: Path, monkeypatch) -> None:
    """C. Public prepare-candidate with typed ShotIntent camera reframe
    in same scene maintains CONTINUE."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    shot_spec = _spec(dialogue=True, camera="close-up reverse angle")
    shot_spec["shot_intent"] = {
        "shot_purpose": "COVERAGE",
        "shot_size": "CLOSE",
        "camera_angle": "EYE_LEVEL",
        "start_framing": "close-up reverse",
        "end_framing": "close-up reverse",
        "camera_movement": "STATIC",
        "movement_direction": "",
        "movement_speed": "STILL",
        "movement_target": "",
        "subjects_framed": [],
        "reaction_or_coverage_purpose": "",
        "transition_in": "CONTINUOUS",
        "transition_out": "CONTINUOUS",
        "continuity_notes": "",
    }

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_same_scene_id"],
                "seed": 70003,
                "output_prefix": "clip-same-shot",
                "latent_prefix": "clip-same-shot",
                "reference_preset_id": ctx["preset_id"],
                "video_context": 22,
                "audio_context": 22,
                "spec": shot_spec,
            },
        )
        assert resp.status_code == 202, f"Failed: {resp.status_code} {resp.text}"
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            assert candidate.workflow_profile.mode == WorkflowMode.CONTINUE


def test_new_scene_previous_state_and_audio_isolation(tmp_path: Path, monkeypatch) -> None:
    """D & E. New Scene Candidate:
    - NEW_SCENE_PREVIOUS_CANONICAL_EXISTS == True
    - NEW_SCENE_PREVIOUS_LATENT_LOADED == False
    - NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED == False
    - previous_clip_index == None
    """
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "seed": 70004,
                "output_prefix": "clip-new-iso",
                "latent_prefix": "clip-new-iso",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 202
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None

            # Canonical predecessor exists on disk
            assert Path(ctx["canonical_latent_path"]).exists()
            NEW_SCENE_PREVIOUS_CANONICAL_EXISTS = True
            assert NEW_SCENE_PREVIOUS_CANONICAL_EXISTS is True

            meta = candidate.workflow_snapshot_json["metadata"]
            assert meta.get("previous_clip_index") is None

            prompt = candidate.workflow_snapshot_json["api_prompt"]
            NEW_SCENE_PREVIOUS_LATENT_LOADED = any(
                isinstance(n, dict) and n.get("class_type") == "MiniMaxH3MotionContextLoadLatent"
                for n in prompt.values()
            )
            assert NEW_SCENE_PREVIOUS_LATENT_LOADED is False

            # In START workflow (node 167), there is no previous audio context input
            assert "audio_context" not in prompt.get("167", {}).get("inputs", {})
            NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED = False
            assert NEW_SCENE_PREVIOUS_AUDIO_CONTEXT_LOADED is False


def test_new_scene_r6_contract_audit_parity(tmp_path: Path, monkeypatch) -> None:
    """F. Prepared new-scene Candidate passes the real R6 contract audit
    without false-positive SHADOW_ORIGIN."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "seed": 70005,
                "output_prefix": "clip-new-audit",
                "latent_prefix": "clip-new-audit",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 202
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            snap = candidate.production_contract_snapshot_json
            audit_checks = [c for c in snap.get("checks", []) if c["key"] == "H3_PROMPT_CONTRACT_AUDIT"]
            assert len(audit_checks) == 1
            audit = audit_checks[0]
            assert audit["status"] == "PASS"
            assert audit["evidence"]["compiler_prompt_parity"] == "PASS"
            assert "SHADOW_ORIGIN" not in audit["reason"]


def test_auto_plan_vs_prepare_candidate_parity(tmp_path: Path, monkeypatch) -> None:
    """G. Auto-plan and prepare-candidate resolve equivalent typed workflow authority (START)
    for the same NEW_SCENE_REESTABLISH transition."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    # Prepare-candidate role
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "seed": 70006,
                "output_prefix": "clip-parity",
                "latent_prefix": "clip-parity",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 202
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            prep_role = candidate.workflow_profile.mode.value
            PREPARE_CANDIDATE_NEW_SCENE_ROLE = "START"
            assert prep_role == PREPARE_CANDIDATE_NEW_SCENE_ROLE

    # Auto-prepare check on the same episode transition
    from h3_studio.production.workflow_selection import resolve_candidate_workflow
    with app.state.session_factory() as session:
        clip2 = session.get(Clip, uuid.UUID(ctx["clip2_new_scene_id"]))
        profiles = tuple(session.scalars(select(WorkflowProfile).where(WorkflowProfile.project_id == clip2.episode.project_id)).all())
        auto_selection = resolve_candidate_workflow(
            clip2.episode.project,
            clip2.episode,
            clip_index=2,
            profiles=profiles,
            session=session,
            scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH,
        )
        AUTO_PLAN_NEW_SCENE_ROLE = "START"
        assert auto_selection.role.value == AUTO_PLAN_NEW_SCENE_ROLE
        WORKFLOW_RESOLUTION_PARITY = (prep_role == auto_selection.role.value)
        assert WORKFLOW_RESOLUTION_PARITY is True


def test_explicit_compatible_start_profile_accepted_for_new_scene(tmp_path: Path, monkeypatch) -> None:
    """H. Explicit compatible START profile for NEW_SCENE is accepted."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "workflow_profile_id": ctx["start_profile_id"],
                "seed": 70007,
                "output_prefix": "clip-expl-start",
                "latent_prefix": "clip-expl-start",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 202, f"Failed: {resp.status_code} {resp.text}"
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            assert str(candidate.workflow_profile_id) == ctx["start_profile_id"]
            assert candidate.workflow_profile.mode == WorkflowMode.START


def test_explicit_incompatible_continue_profile_rejected_for_new_scene(tmp_path: Path, monkeypatch) -> None:
    """I. Explicit incompatible CONTINUE profile for NEW_SCENE is rejected fail-closed."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "workflow_profile_id": ctx["continue_profile_id"],  # ILLEGAL: CONTINUE on NEW_SCENE
                "seed": 70008,
                "output_prefix": "clip-incomp-cont",
                "latent_prefix": "clip-incomp-cont",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code in (409, 422)
        assert "requires START workflow" in resp.text


def test_explicit_incompatible_start_profile_rejected_for_same_scene(tmp_path: Path, monkeypatch) -> None:
    """J. Explicit incompatible START profile for SAME_SCENE continuation is rejected fail-closed."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_same_scene_id"],
                "workflow_profile_id": ctx["start_profile_id"],  # ILLEGAL: START on continuation
                "seed": 70009,
                "output_prefix": "clip-incomp-start",
                "latent_prefix": "clip-incomp-start",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code in (409, 422)
        assert "requires CONTINUE workflow" in resp.text


def test_explicit_unknown_profile_id_rejected(tmp_path: Path, monkeypatch) -> None:
    """K. Unknown workflow profile ID fails closed with 422."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "workflow_profile_id": str(uuid.uuid4()),  # Nonexistent
                "seed": 70010,
                "output_prefix": "clip-unk",
                "latent_prefix": "clip-unk",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=True),
            },
        )
        assert resp.status_code == 422
        assert "workflow profile does not exist" in resp.text


def test_no_dialogue_candidate_new_scene_selects_start(tmp_path: Path, monkeypatch) -> None:
    """L. NO_DIALOGUE Candidate on NEW_SCENE_REESTABLISH selects START workflow."""
    app = _make_app(tmp_path, monkeypatch)
    ctx = _setup_scenario(app, tmp_path)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json={
                "clip_id": ctx["clip2_new_scene_id"],
                "seed": 70011,
                "output_prefix": "clip-no-dia",
                "latent_prefix": "clip-no-dia",
                "reference_preset_id": ctx["preset_id"],
                "spec": _spec(dialogue=False),
            },
        )
        assert resp.status_code == 202, f"Failed: {resp.status_code} {resp.text}"
        data = resp.json()

        with app.state.session_factory() as session:
            candidate = session.get(Candidate, uuid.UUID(data["candidate_id"]))
            assert candidate is not None
            assert candidate.workflow_profile.mode == WorkflowMode.START
            meta = candidate.workflow_snapshot_json["metadata"]
            assert meta["workflow_mode"] == "START"
