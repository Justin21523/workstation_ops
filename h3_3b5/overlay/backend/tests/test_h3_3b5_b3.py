"""H3-3b5 Step 4 (B3): FL2VA I2V empty-scene integration tests (CPU-only)."""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from h3_studio.core.config import AppSettings, get_settings
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary
from h3_studio.db.base import Base
from h3_studio.db.models import (
    Act,
    Beat,
    Candidate,
    Clip,
    Entity,
    Episode,
    EpisodePromptSetting,
    Project,
    PromptScene,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Scene,
    Speaker,
    Subject,
    WorkflowProfile,
)
from h3_studio.db.session import create_database_engine
from h3_studio.domain.enums import (
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    WorkflowMode,
    WorkflowRole,
)
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.service import RuntimeStatus
from h3_studio.planning.h3_prompt_v3 import empty_plate
from h3_studio.planning.h3_prompt_v3.compiler import compile_v31
from h3_studio.planning.h3_prompt_v3.coverage import check_v31
from h3_studio.workflows.injector import ReferenceInjection, WorkflowInjectionRequest, WorkflowInjector
from h3_studio.workflows.loader import WorkflowTemplateLoader
from h3_studio.workflows.manifest import ManifestRegistry, validate_manifest_against_workflow
from h3_studio.workflows.projection import resolve_workflow_runtime_geometry


def _write_png_1x1(path: Path) -> Path:
    import base64

    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ZkAAAAASUVORK5CYII="
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes)
    return path


def _sha256_bytes(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _alembic_cfg(db_url: str, root: Path, db_name: str) -> Config:
    backend_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_empty_fl2va_manifest_template_and_injector(tmp_path: Path) -> None:
    registry = ManifestRegistry.load_builtin()
    manifest = registry.get("h3_empty_fl2va_i2v")
    assert manifest.template_filename == "H3_EMPTY_FL2VA_I2V_16GB.json"
    assert manifest.capabilities.picture_slots == 1
    assert manifest.capabilities.audio_slots == 0

    template_root = Path(__file__).resolve().parents[1] / "src" / "h3_studio" / "resources" / "workflow_manifests"
    loader = WorkflowTemplateLoader(template_root)
    template = loader.load(manifest.template_filename)
    validate_manifest_against_workflow(manifest, template)
    geometry = resolve_workflow_runtime_geometry(manifest, loader)
    assert geometry.fps == 24
    assert geometry.output_frames > 0

    injector = WorkflowInjector(loader, registry)
    injected = injector.build(
        WorkflowInjectionRequest(
            profile_key="h3_empty_fl2va_i2v",
            clip_index=1,
            prompt="integrated_multimodal_description: Empty stone harbor quay at dawn.",
            seed=53005,
            output_prefix="test/empty_001",
            latent_prefix="test/empty_latent_001",
            references=(
                ReferenceInjection(
                    slot_kind=ReferenceSlotKind.PICTURE,
                    slot_index=1,
                    input_path="plate_53005.png",
                    role="EMPTY_PLATE",
                ),
            ),
        )
    )
    prompt_graph = injected.prompt
    assert prompt_graph["169"]["inputs"]["image"] == "plate_53005.png"
    assert prompt_graph["136"]["class_type"] == "MiniMaxH3ImageToVideo"
    assert prompt_graph["136"]["inputs"]["first_frame"] == ["169", 0]
    assert prompt_graph["132"]["inputs"]["value"] == pytest.approx(5.0)
    assert prompt_graph["129"]["inputs"]["noise_seed"] == 53005
    assert prompt_graph["167"]["class_type"] == "MiniMaxH3MotionContextSaveLatent"


def test_compiler_v31_empty_plate_structure_and_coverage() -> None:
    spec = {
        "purpose": "Establish the empty stone harbor at dawn before anyone arrives.",
        "story_intent": "Create calm anticipation overlooking the quiet water.",
        "style": "Warm cinematic coastal storybook realism, natural morning daylight.",
        "continuity": "Empty establishing quay with gentle water ripples.",
        "camera": "Slow steady wide establishing pan across the empty stone pier.",
        "actions": "Small waves lap against the moorings and gulls glide high overhead.",
        "audio": "Gentle harbor water lapping and faint morning sea breeze.",
        "music_intent": "None",
        "ending_state": "Harbor quay remains quiet and uninhabited as light warms the stone.",
        "planned_ending_state": "Quiet uninhabited quay.",
        "dialogue_turns": [],
        "intentional_vocal_events": [],
        "bindings": [],
    }
    inputs = {
        "mode": "START",
        "fps": 24,
        "frames": 120,
        "context_frames": 22,
        "visual_style": "Warm coastal storybook animation.",
        "characters": [],
        "voices": {},
        "settings": {"empty_style": "positive", "prompt_compiler": "v3"},
        "scene": {
            "scene_id": "harbor_empty",
            "location": "Stone harbor quay",
            "time_of_day": "Dawn",
            "lighting": "Soft golden sunlight",
            "landmarks": "Old stone bollard and calm bay",
            "ambience": "Gentle harbor water lapping against stone steps",
            "people_policy": "empty",
        },
        "empty_plate": {"reference_id": str(uuid.uuid4()), "checksum": "abc123"},
        "spatial_sides": {},
    }
    compiled = compile_v31(spec, inputs)
    assert compiled["empty_plate"] is True
    assert compiled["empty_scene"] is True
    assert check_v31(spec, compiled) == []
    prompt = compiled["prompt"]
    assert prompt.startswith("integrated_multimodal_description:")
    assert "<d>" not in prompt and "<Audio" not in prompt
    assert "Opening cleanly from the initial frame" in prompt


def test_ensure_empty_plate_reference_explicit_and_autogen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = AppSettings(project_root=tmp_path, database_filename="unit.db")
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)
    settings = AppSettings(project_root=tmp_path)

    with Session(engine) as session:
        proj = Project(slug="p-empty", name="Empty Test", settings_json={"visual_style": {"text": "Storybook"}})
        session.add(proj)
        session.flush()

        explicit_file = _write_png_1x1(tmp_path / "references" / "explicit.png")
        explicit_ref = Reference(
            project_id=proj.id,
            key="harbor-explicit",
            media_type=ReferenceMediaType.IMAGE,
            source_uri="manual:plate",
            managed_path=str(explicit_file),
            version=1,
            checksum=_sha256_bytes(explicit_file),
            is_active=True,
            is_locked=True,
        )
        session.add(explicit_ref)
        session.flush()

        scene_a = PromptScene(
            project_id=proj.id,
            scene_id="harbor_explicit",
            location="Quay",
            time_of_day="Dawn",
            lighting="Warm",
            landmarks="Arch",
            ambience="Gentle water",
            people_policy="empty",
            empty_plate_reference_id=explicit_ref.id,
        )
        session.add(scene_a)
        session.flush()

        called = False

        def fail_subproc(*args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("subprocess must not run when empty_plate_reference_id is set")

        monkeypatch.setattr(empty_plate.subprocess, "run", fail_subproc)
        got = empty_plate.ensure_empty_plate_reference(session, proj, scene_a, settings=settings)
        assert got.id == explicit_ref.id
        assert called is False

        scene_b = PromptScene(
            project_id=proj.id,
            scene_id="harbor_autogen",
            location="Stone Pier",
            time_of_day="Morning",
            lighting="Clear light",
            landmarks="Lighthouse",
            ambience="Sea wind",
            people_policy="empty",
        )
        session.add(scene_b)
        session.flush()

        qc_calls = []

        def fake_run(cmd, *args, **kwargs):
            bin_name = cmd[0]
            if bin_name == empty_plate.IMG_GEN_BIN:
                out_dir = Path(cmd[cmd.index("--out") + 1])
                seed = cmd[cmd.index("--seed") + 1]
                img = _write_png_1x1(out_dir / f"plate_{seed}.png")
                return subprocess.CompletedProcess(cmd, 0, stdout=f"{img}\n", stderr="")
            if bin_name == empty_plate.PEOPLE_QC_BIN:
                qc_calls.append(kwargs.get("env", {}).get("CUDA_VISIBLE_DEVICES"))
                verdict = "WARN" if len(qc_calls) == 1 else "PASS"
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps([{"verdict": verdict}]), stderr="")
            raise AssertionError(f"unexpected command: {cmd}")

        monkeypatch.setattr(empty_plate.subprocess, "run", fake_run)
        auto_ref = empty_plate.ensure_empty_plate_reference(session, proj, scene_b, settings=settings)
        assert qc_calls == ["", ""]
        assert auto_ref.is_locked is True
        assert auto_ref.source_uri == "img-gen:qwen-turbo:53006"
        assert scene_b.empty_plate_reference_id == auto_ref.id
        assert (tmp_path / auto_ref.managed_path).is_file()


def test_prepare_planned_candidate_routes_empty_scene_vs_legacy_switch_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from h3_studio.api.routes import planning as planning_module
    from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

    object_info = json.loads((Path(__file__).parent / "fixtures_object_info_h3_start.json").read_text())
    object_info["MiniMaxH3ImageToVideo"] = {
        "input": {
            "required": {
                "clip": ["CLIP", {}],
                "vae": ["VAE", {}],
                "first_frame": ["IMAGE", {}],
                "prompt": ["STRING", {"multiline": True}],
                "width": ["INT", {"default": 736}],
                "height": ["INT", {"default": 416}],
                "length": ["INT", {"default": 121}],
            },
            "optional": {},
        },
        "output": ["CONDITIONING", "LATENT", "INT"],
        "name": "MiniMaxH3ImageToVideo",
    }

    class _FakeComfy:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def object_info_all(self) -> dict:
            return object_info

    class _MockRuntime:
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

    monkeypatch.setattr(planning_module, "ComfyUIClient", _FakeComfy)

    db_name = "b3_route.db"
    db_url = f"sqlite:///{tmp_path / db_name}"
    monkeypatch.setenv("H3_STUDIO_PROJECT_ROOT", str(tmp_path / "studio"))
    monkeypatch.setenv("H3_STUDIO_DATABASE_FILENAME", db_name)
    get_settings.cache_clear()
    try:
        settings = AppSettings(
            environment="test",
            project_root=tmp_path / "studio",
            database_filename=db_name,
            comfyui_output_root=tmp_path / "comfyui-output",
            comfyui_input_root=tmp_path / "comfyui-input",
            telegram_enabled=False,
            discord_enabled=False,
            mobile_notifications_enabled=False,
        )
        (tmp_path / "studio").mkdir(parents=True, exist_ok=True)
        settings.comfyui_output_root.mkdir(parents=True, exist_ok=True)
        settings.comfyui_input_root.mkdir(parents=True, exist_ok=True)
        settings.resolved_candidate_video_root.mkdir(parents=True, exist_ok=True)
        settings.resolved_candidate_latent_root.mkdir(parents=True, exist_ok=True)
        command.upgrade(_alembic_cfg(db_url, tmp_path / "studio", db_name), "head")

        plate_file = _write_png_1x1(settings.resolved_project_root / "references" / "empty_53005.png")
        luca_img = _write_png_1x1(settings.resolved_project_root / "references" / "luca.png")
        luca_wav = settings.resolved_project_root / "references" / "luca.wav"
        luca_wav.write_bytes(b"RIFF" + b"\x00" * 32)

        engine = create_database_engine(settings)
        with Session(engine) as session:
            proj = Project(
                slug="b3-proj",
                name="B3 Project",
                settings_json={"visual_style": {"text": "Warm storybook realism"}},
            )
            session.add(proj)
            session.flush()

            plate_ref = Reference(
                project_id=proj.id,
                key="empty-plate-harbor",
                media_type=ReferenceMediaType.IMAGE,
                source_uri="img-gen:qwen-turbo:53005",
                managed_path=str(plate_file.relative_to(settings.resolved_project_root)),
                version=1,
                checksum=_sha256_bytes(plate_file),
                is_active=True,
                is_locked=True,
            )
            session.add(plate_ref)
            session.flush()
            ref_luca_pic = Reference(
                project_id=proj.id,
                key="luca-pic",
                media_type=ReferenceMediaType.IMAGE,
                source_uri="references/luca.png",
                managed_path=str(luca_img.relative_to(settings.resolved_project_root)),
                version=1,
                checksum=_sha256_bytes(luca_img),
                is_active=True,
                is_locked=True,
            )
            ref_luca_aud = Reference(
                project_id=proj.id,
                key="luca-aud",
                media_type=ReferenceMediaType.AUDIO,
                source_uri="references/luca.wav",
                managed_path=str(luca_wav.relative_to(settings.resolved_project_root)),
                version=1,
                checksum=_sha256_bytes(luca_wav),
                is_active=True,
                is_locked=True,
            )
            entity_luca = Entity(project=proj, key="luca_entity", display_name="Luca")
            subject_luca = Subject(project=proj, entity=entity_luca, key="luca", display_name="Luca")
            speaker_luca = Speaker(project=proj, subject=subject_luca, entity=entity_luca, key="s1", display_name="Luca")
            scene = PromptScene(
                project_id=proj.id,
                scene_id="harbor_empty",
                location="Stone harbor quay",
                time_of_day="Dawn",
                lighting="Soft golden sun",
                landmarks="Stone bollards",
                ambience="Gentle harbor water lapping against stone quay",
                people_policy="empty",
                empty_plate_reference_id=plate_ref.id,
            )
            session.add_all([plate_ref, ref_luca_pic, ref_luca_aud, entity_luca, subject_luca, speaker_luca, scene])
            session.flush()

            preset = ReferencePreset(project=proj, key="default_preset", display_name="Default", version=1, is_active=True, is_locked=True)
            session.add(preset)
            session.flush()
            session.add_all([
                ReferencePresetMember(preset=preset, reference=ref_luca_pic, subject=subject_luca, slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, role="CHARACTER_IDENTITY"),
                ReferencePresetMember(preset=preset, reference=ref_luca_aud, subject=subject_luca, speaker=speaker_luca, slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, role="VOICE", is_primary_voice=True),
            ])
            ensure_builtin_workflow_profiles(session, proj)

            ep_v3 = Episode(
                project_id=proj.id, episode_number=1, title="Empty V3", target_runtime_sec=60,
                bible_json={"premise": "Harbor dawn", "theme": "calm"},
                settings_json={"default_workflow_set_key": "default", "automation_mode": "MANUAL"},
            )
            act_v3 = Act(episode=ep_v3, sequence_number=1, title="Act 1")
            sc_v3 = Scene(act=act_v3, sequence_number=1, title="S1", location="Harbor", transition_json={"execution_transition": "NEW_SCENE_REESTABLISH"})
            bt_v3 = Beat(scene=sc_v3, sequence_number=1, title="B1", min_clip_budget=1, target_clip_budget=1, max_clip_budget=1)

            ep_legacy = Episode(
                project_id=proj.id, episode_number=2, title="Legacy Off", target_runtime_sec=60,
                bible_json={"premise": "Harbor dawn", "theme": "calm"},
                settings_json={"default_workflow_set_key": "default", "automation_mode": "MANUAL"},
            )
            act_leg = Act(episode=ep_legacy, sequence_number=1, title="Act 1")
            sc_leg = Scene(act=act_leg, sequence_number=1, title="S1", location="Harbor", transition_json={"execution_transition": "NEW_SCENE_REESTABLISH"})
            bt_leg = Beat(scene=sc_leg, sequence_number=1, title="B1", min_clip_budget=1, target_clip_budget=1, max_clip_budget=1)

            session.add_all([ep_v3, act_v3, sc_v3, bt_v3, ep_legacy, act_leg, sc_leg, bt_leg])
            session.flush()
            session.add_all([
                EpisodePromptSetting(episode_id=ep_v3.id, prompt_compiler="v3", default_scene_id="harbor_empty"),
                EpisodePromptSetting(episode_id=ep_legacy.id, prompt_compiler="legacy", default_scene_id="harbor_empty"),
            ])
            clip_v3 = Clip(
                episode=ep_v3, act=act_v3, scene=sc_v3, beat=bt_v3, clip_index=1,
                status=ClipStatus.PLANNED, expected_first_speaker="", expected_last_speaker="",
            )
            clip_legacy = Clip(
                episode=ep_legacy, act=act_leg, scene=sc_leg, beat=bt_leg, clip_index=1,
                status=ClipStatus.PROMPT_READY, expected_first_speaker="", expected_last_speaker="",
            )
            session.add_all([clip_v3, clip_legacy])
            session.commit()
            v3_clip_id, leg_clip_id = str(clip_v3.id), str(clip_legacy.id)

        async def no_startup(_application: object) -> RecoverySummary:
            return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())

        ending_text = "The empty stone harbor remains calm in morning light."
        base_spec = {
            "purpose": "Establish the empty stone harbor before any arrival.",
            "story_intent": "Quiet morning coastal stillness over the stone pier.",
            "style": "Warm cinematic coastal storybook realism, natural daylight.",
            "continuity": "Empty harbor view across calm water.",
            "camera": "Slow steady wide establishing pan over the stone pier.",
            "actions": "Gentle ripples lap against the moorings as seabirds circle high above.",
            "audio": "Gentle harbor water lapping and faint morning coastal wind.",
            "music_intent": "None",
            "ending_state": ending_text,
            "planned_ending_state": {
                "description": ending_text,
                "character_states": {},
                "environment_state": {
                    "scene_continuity_mode": "SAME_SCENE",
                    "source": "SCENE_BEAT_AUTHORITY",
                    "future_arc_excluded_from_current_prompt": True,
                },
                "camera_state": {"description": ending_text},
                "story_state": {"purpose": "Establish empty harbor", "expected_ending": ending_text},
                "continuity_notes": "Empty harbor establishing shot.",
                "speaker_boundary": {
                    "first_speaker": None,
                    "last_speaker": None,
                    "active_speaker_at_boundary": None,
                    "silent_tail_seconds": 0.0,
                    "all_mouths_closed_at_boundary": True,
                },
            },
            "dialogue_turns": [],
            "intentional_vocal_events": [],
            "clip_mode": "ACTION",
            "scene_id": "harbor_empty",
            "bindings": [
                {
                    "speaker_key": "s1",
                    "subject_index": 1,
                    "character_label": "luca",
                    "picture_slot_indexes": [1],
                    "audio_slot_index": 1,
                }
            ],
        }
        application = create_app(settings, startup_recovery=no_startup)
        with TestClient(application) as client:
            application.state.runtime_service = _MockRuntime()
            r_v3 = client.post(
                "/api/v1/planning/prepare-candidate",
                json={
                    "clip_id": v3_clip_id,
                    "spec": base_spec,
                    "seed": 53005,
                    "output_prefix": "b3/v3_clip1",
                    "latent_prefix": "b3/v3_clip1_lat",
                },
            )
            assert r_v3.status_code == 202, r_v3.text
            cand_id_v3 = r_v3.json()["candidate_id"]
            with Session(engine) as s:
                c_row = s.get(Candidate, uuid.UUID(cand_id_v3))
                prof = s.get(WorkflowProfile, c_row.workflow_profile_id)
                assert prof.key == "h3_empty_fl2va_i2v"
                assert c_row.workflow_snapshot_json["api_prompt"]["138"]["inputs"]["value"].startswith(
                    "integrated_multimodal_description:"
                )
                assert c_row.final_prompt.startswith("integrated_multimodal_description:")
                assert (c_row.qc_review_json or {}).get("v31", {}).get("empty_plate") is True
                staged_files = list(settings.comfyui_input_root.rglob("*.png"))
                assert len(staged_files) == 1

            r_leg = client.post(
                "/api/v1/planning/prepare-candidate",
                json={
                    "clip_id": leg_clip_id,
                    "spec": base_spec,
                    "seed": 53006,
                    "output_prefix": "b3/leg_clip1",
                    "latent_prefix": "b3/leg_clip1_lat",
                },
            )
            assert r_leg.status_code == 202, r_leg.text
            with Session(engine) as s:
                c_leg = s.get(Candidate, uuid.UUID(r_leg.json()["candidate_id"]))
                prof_leg = s.get(WorkflowProfile, c_leg.workflow_profile_id)
                assert prof_leg.key == "h3_start_voicelock"
    finally:
        get_settings.cache_clear()


def test_alembic_j9k0l1m2n3o4_upgrade_downgrade_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_name = "mig_b3.db"
    db_url = f"sqlite:///{tmp_path / db_name}"
    monkeypatch.setenv("H3_STUDIO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("H3_STUDIO_DATABASE_FILENAME", db_name)
    get_settings.cache_clear()
    try:
        cfg = _alembic_cfg(db_url, tmp_path, db_name)
        settings = AppSettings(project_root=tmp_path, database_filename=db_name)
        command.upgrade(cfg, "head")
        engine = create_database_engine(settings)
        cols = {c["name"] for c in inspect(engine).get_columns("prompt_scenes")}
        assert "empty_plate_reference_id" in cols

        command.downgrade(cfg, "i8j9k0l1m2n3")
        engine = create_database_engine(settings)
        cols_down = {c["name"] for c in inspect(engine).get_columns("prompt_scenes")}
        assert "empty_plate_reference_id" not in cols_down

        command.upgrade(cfg, "j9k0l1m2n3o4")
        engine = create_database_engine(settings)
        cols_up = {c["name"] for c in inspect(engine).get_columns("prompt_scenes")}
        assert "empty_plate_reference_id" in cols_up
    finally:
        get_settings.cache_clear()
