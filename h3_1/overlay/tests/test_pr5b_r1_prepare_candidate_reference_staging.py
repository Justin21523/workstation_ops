"""PR-5B-R1 -- Prepare-Candidate Reference Staging Parity Fix.

Regression coverage for the real, reproducible defect PR-5B's Pre-Flight App
Acceptance found (docs/PR5B_PREFLIGHT_APP_ACCEPTANCE.md, Finding 2):
`prepare_planned_candidate` (POST /api/v1/planning/prepare-candidate) never
called `stage_reference_injections` before candidate generation, in any of
its three reference-source branches (reference_preset_id, reference_ids,
direct references). Every reference_snapshot entry's "staging" field stayed
null, so `build_voice_authority_evidence` always computed
`staged_checksum=None != source_checksum`, permanently failing the REQUIRED
REFERENCE_VOICE_ROLES obligation for any dialogue Candidate prepared through
this route.

This file proves the fix restores staging parity with the already-correct
live-LLM path (auto_plan_next_clip) for all three branches, that staging
evidence lands in the Candidate snapshot with real checksums, that voice
authority is genuinely satisfied (not vacuously bypassed), that a checksum
mismatch still fails closed, and that NO_DIALOGUE preparation is unaffected.

Uses generic characters (Nova/Theo) throughout -- no character-specific
production branching is introduced by this fix.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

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
    ReferenceBinding,
    ReferencePreset,
    ReferencePresetMember,
    Scene,
    Speaker,
    Subject,
)
from h3_studio.domain.enums import ClipStatus, ReferenceMediaType, ReferenceSlotKind
from h3_studio.integrations.runtime.controller import RuntimeMode
from h3_studio.integrations.runtime.service import RuntimeStatus
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


async def _no_startup_recovery(_application: object) -> RecoverySummary:
    return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())


class _MockRuntimeService:
    """Established pattern (tests/test_preflight_safety.py): stub runtime
    reachability so clip_preflight's Local LLM/ComfyUI checks pass without a
    real llama-server or ComfyUI process -- no production behavior change,
    only the external-process reachability probe is stubbed."""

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


def _make_app(tmp_path: Path) -> FastAPI:
    settings = AppSettings(
        environment="test",
        project_root=tmp_path / "studio",
        database_url=f"sqlite:///{tmp_path / 'studio.db'}",
        comfyui_output_root=tmp_path / "comfyui-output",
        # The real default (/mnt/c/ai_tools/comfyui/input) is a protected
        # path -- staged references must land in a disposable, test-owned
        # directory instead.
        comfyui_input_root=tmp_path / "comfyui-input",
    )
    application = create_app(settings, startup_recovery=_no_startup_recovery)
    Base.metadata.create_all(application.state.engine)
    application.state.runtime_service = _MockRuntimeService()
    # Storage preflight requires the candidate video/latent target
    # directories (or their parent) to already exist and be writable.
    settings.resolved_candidate_video_root.mkdir(parents=True, exist_ok=True)
    settings.resolved_candidate_latent_root.mkdir(parents=True, exist_ok=True)
    return application


# PR-5B-R2 parity fix (prepare_planned_candidate now genuinely calls
# ComfyUI's real object_info endpoint via _comfyui_object_info, matching
# auto_plan_next_clip) means every /prepare-candidate call in this file must
# now supply a working object_info double -- otherwise it depends on this
# machine's real local ComfyUI and fails LoadImage's dropdown-choices check
# (a snapshot of a *different* machine's own input directory). Real,
# accurate snapshot -- see tests/fixtures_object_info_h3_start.json's own
# module docstring in test_pr5b_r2_offline_injector_validation.py for
# provenance; only LoadImage's choices are emptied, nothing else.
OBJECT_INFO_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures_object_info_h3_start.json").read_text()
)


class _ObjectInfoOnlyFakeComfyUIClient:
    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> _ObjectInfoOnlyFakeComfyUIClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def object_info_all(self) -> dict:
        return OBJECT_INFO_FIXTURE


def _install_object_info_double(monkeypatch) -> None:
    import h3_studio.api.routes.planning as planning_module

    monkeypatch.setattr(planning_module, "ComfyUIClient", _ObjectInfoOnlyFakeComfyUIClient)


def _write_media(project_root: Path, relative: str, payload: bytes) -> str:
    path = project_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _seed_two_speaker_preset(app: FastAPI) -> dict:
    """Nova + Theo: two Subjects, two Speakers, two IMAGE + two AUDIO
    references (real backing files with real checksums), one ReferencePreset
    with PICTURE/AUDIO members (is_primary_voice=True), active + locked."""

    project_root = app.state.settings.resolved_project_root
    with app.state.session_factory() as session:
        project = Project(name="PR5B-R1", slug=f"pr5b-r1-{uuid.uuid4().hex[:8]}", settings_json={})
        episode = Episode(
            project=project, episode_number=1, title="Pilot",
            bible_json={"premise": "A workshop scene.", "theme": "arrival"},
        )
        act = Act(episode=episode, sequence_number=1, title="Act One")
        scene = Scene(
            act=act, sequence_number=1, title="Scene One", location="workshop",
            # Clip 1 (episode START) has no previous canonical scene to
            # continue from -- the legacy location-fallback default
            # (SAME_SCENE_CONTINUATION) is invalid for it.
            transition_json={"execution_transition": "NEW_SCENE_REESTABLISH"},
        )
        beat = Beat(scene=scene, sequence_number=1, title="Beat One")
        clip = Clip(
            episode=episode, act=act, scene=scene, beat=beat,
            clip_index=1, status=ClipStatus.PROMPT_READY,
        )

        entity_nova = Entity(project=project, key="nova_entity", display_name="Nova")
        entity_theo = Entity(project=project, key="theo_entity", display_name="Theo")
        subject_nova = Subject(project=project, entity=entity_nova, key="nova_subject", display_name="Nova Subject")
        subject_theo = Subject(project=project, entity=entity_theo, key="theo_subject", display_name="Theo Subject")
        speaker_nova = Speaker(project=project, subject=subject_nova, entity=entity_nova, key="nova", display_name="Nova Speaker")
        speaker_theo = Speaker(project=project, subject=subject_theo, entity=entity_theo, key="theo", display_name="Theo Speaker")

        image_nova_checksum = _write_media(project_root, "reference_media/nova_picture.png", b"fake-png-bytes-nova")
        image_theo_checksum = _write_media(project_root, "reference_media/theo_picture.png", b"fake-png-bytes-theo")
        audio_nova_checksum = _write_media(project_root, "reference_media/nova_audio.wav", b"fake-wav-bytes-nova")
        audio_theo_checksum = _write_media(project_root, "reference_media/theo_audio.wav", b"fake-wav-bytes-theo")

        image_nova = Reference(
            project=project, key="nova_picture", media_type=ReferenceMediaType.IMAGE,
            source_uri="reference_media/nova_picture.png", version=1,
            checksum=image_nova_checksum, is_active=True, is_locked=True,
        )
        image_theo = Reference(
            project=project, key="theo_picture", media_type=ReferenceMediaType.IMAGE,
            source_uri="reference_media/theo_picture.png", version=1,
            checksum=image_theo_checksum, is_active=True, is_locked=True,
        )
        audio_nova = Reference(
            project=project, key="nova_audio", media_type=ReferenceMediaType.AUDIO,
            source_uri="reference_media/nova_audio.wav", version=1,
            checksum=audio_nova_checksum, is_active=True, is_locked=True,
        )
        audio_theo = Reference(
            project=project, key="theo_audio", media_type=ReferenceMediaType.AUDIO,
            source_uri="reference_media/theo_audio.wav", version=1,
            checksum=audio_theo_checksum, is_active=True, is_locked=True,
        )

        preset = ReferencePreset(
            project=project, key="nova_theo_default", display_name="Nova/Theo Default",
            version=1, is_active=True, is_locked=True,
        )

        session.add_all([
            project, episode, act, scene, beat, clip,
            entity_nova, entity_theo, subject_nova, subject_theo, speaker_nova, speaker_theo,
            image_nova, image_theo, audio_nova, audio_theo, preset,
        ])
        session.flush()

        session.add_all([
            ReferencePresetMember(
                preset=preset, reference=image_nova, subject=subject_nova,
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset, reference=image_theo, subject=subject_theo,
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset, reference=audio_nova, subject=subject_nova, speaker=speaker_nova,
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, role="VOICE", is_primary_voice=True,
            ),
            ReferencePresetMember(
                preset=preset, reference=audio_theo, subject=subject_theo, speaker=speaker_theo,
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, role="VOICE", is_primary_voice=True,
            ),
        ])
        session.commit()

        return {
            "project_id": project.id,
            "episode_id": episode.id,
            "clip_id": clip.id,
            "preset_id": preset.id,
            "image_nova_id": image_nova.id,
            "image_theo_id": image_theo.id,
            "audio_nova_id": audio_nova.id,
            "audio_theo_id": audio_theo.id,
            "audio_nova_checksum": audio_nova_checksum,
        }


def _spec(*, dialogue: bool = True) -> dict:
    base = {
        "purpose": "Establish the workshop; a short exchange.",
        "story_intent": "Open the scene.",
        "style": "documentary realism",
        "continuity": "START of episode.",
        "camera": "A restrained medium two-shot holding both subjects readable.",
        "actions": "Nova sets down a tool.",
        "audio": "workshop ambience",
        "ending_state": "Both characters facing each other.",
        "bindings": [
            {"speaker_key": "nova", "subject_index": 1, "character_label": "Nova",
             "picture_slot_indexes": [1], "audio_slot_index": 1},
            {"speaker_key": "theo", "subject_index": 2, "character_label": "Theo",
             "picture_slot_indexes": [2], "audio_slot_index": 2},
        ],
    }
    if dialogue:
        # Word count tuned to the real dialogue-duration/speech-density
        # window a START Clip's effective footage allows (~5.17s, proven
        # against the real quality_gate in PR-5B's acceptance run): too few
        # words trips SPEECH_DENSITY_REPLAN_REQUIRED, too many trips
        # DIALOGUE_DURATION_OVER_BUDGET.
        base["dialogue_turns"] = [
            {"order": 1, "speaker_key": "nova", "text": "You're here.",
             "listener_behavior": "Theo watches, mouth closed."},
            {"order": 2, "speaker_key": "theo", "text": "Of course.",
             "listener_behavior": "Nova nods, mouth closed."},
            {"order": 3, "speaker_key": "nova", "text": "Let's begin.",
             "listener_behavior": "Theo watches, mouth closed."},
        ]
        base["first_speaker"] = "nova"
        base["last_speaker"] = "nova"
    return base


def _prepare_body(clip_id: uuid.UUID, *, seed: int, dialogue: bool = True, **reference_source) -> dict:
    return {
        "clip_id": str(clip_id),
        "seed": seed,
        "output_prefix": f"pr5b-r1-{seed}",
        "latent_prefix": f"pr5b-r1-{seed}",
        "spec": _spec(dialogue=dialogue),
        **reference_source,
    }


def _get_candidate_for_clip(app: FastAPI, clip_id: uuid.UUID) -> Candidate:
    with app.state.session_factory() as session:
        candidate = session.scalar(select(Candidate).where(Candidate.clip_id == clip_id))
        assert candidate is not None, "expected a persisted Candidate"
        session.expunge(candidate)
        return candidate


def _reference_snapshot(candidate: Candidate) -> list[dict]:
    return (candidate.workflow_snapshot_json or {}).get("metadata", {}).get("reference_snapshot", [])


def _voice_authority(candidate: Candidate) -> dict:
    return (candidate.workflow_snapshot_json or {}).get("metadata", {}).get("voice_authority", {})


# ---------------------------------------------------------------------------
# Branch 1: reference_preset_id
# ---------------------------------------------------------------------------


def test_prepare_candidate_preset_branch_stages_references_and_satisfies_voice_authority(
    tmp_path: Path, monkeypatch,
) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)
    _install_object_info_double(monkeypatch)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(
                seed_data["clip_id"], seed=101, reference_preset_id=str(seed_data["preset_id"]),
            ),
        )
    assert resp.status_code == 202, resp.text
    candidate = _get_candidate_for_clip(app, seed_data["clip_id"])

    snapshot = _reference_snapshot(candidate)
    audio_items = [item for item in snapshot if item.get("slot_kind") == "AUDIO"]
    assert len(audio_items) == 2
    for item in audio_items:
        staging = item.get("staging")
        assert staging is not None, "staging must not be null after the fix"
        assert staging.get("destination_checksum") == item.get("checksum")
        assert staging.get("source_exists") is True
        assert staging.get("destination_exists") is True
        assert staging.get("verified") is True
        assert staging.get("staged_input_path")

    voice = _voice_authority(candidate)
    assert voice.get("required_primary_voice_references") == 2
    assert voice.get("valid") is True
    for binding in voice.get("bindings", []):
        assert binding.get("staged_checksum") == binding.get("source_checksum")
        assert binding.get("valid") is True

    contract = candidate.production_contract_snapshot_json or {}
    coverage_row = next(
        (
            row
            for check in contract.get("checks", [])
            if isinstance(check, dict) and check.get("key") == "H3_PROMPT_SEMANTIC_COVERAGE"
            for row in (check.get("evidence", {}).get("coverage_report", {}).get("rows", []))
            if isinstance(row, dict) and row.get("obligation_key") == "REFERENCE_VOICE_ROLES"
        ),
        None,
    )
    if coverage_row is not None:
        assert coverage_row.get("status") == "VERIFIED_DETERMINISTIC"


# ---------------------------------------------------------------------------
# Branch 2: reference_ids
# ---------------------------------------------------------------------------


def _seed_locked_bindings(app: FastAPI, seed_data: dict) -> None:
    """Locked ReferenceBinding rows: the identity system
    validate_locked_speaker_graph (used when no ReferencePreset is
    supplied) checks against, independent of the ReferencePreset/member
    system used by the preset branch."""

    with app.state.session_factory() as session:
        project = session.get(Project, seed_data["project_id"])
        from h3_studio.workflows.registry import ensure_builtin_workflow_profiles

        materialized = ensure_builtin_workflow_profiles(session, project)
        start_profile = next(p for p in materialized if p.mode.value == "START")
        session.add_all([
            ReferenceBinding(
                reference_id=seed_data["image_nova_id"], workflow_profile_id=start_profile.id,
                subject_key="nova_subject", entity_label="Nova",
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=1, is_active=True, is_locked=True,
            ),
            ReferenceBinding(
                reference_id=seed_data["image_theo_id"], workflow_profile_id=start_profile.id,
                subject_key="theo_subject", entity_label="Theo",
                slot_kind=ReferenceSlotKind.PICTURE, slot_index=2, is_active=True, is_locked=True,
            ),
            ReferenceBinding(
                reference_id=seed_data["audio_nova_id"], workflow_profile_id=start_profile.id,
                speaker_key="nova", entity_label="Nova",
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=1, is_active=True, is_locked=True,
            ),
            ReferenceBinding(
                reference_id=seed_data["audio_theo_id"], workflow_profile_id=start_profile.id,
                speaker_key="theo", entity_label="Theo",
                slot_kind=ReferenceSlotKind.AUDIO, slot_index=2, is_active=True, is_locked=True,
            ),
        ])
        session.commit()


def test_prepare_candidate_reference_ids_branch_stages_references(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)
    _seed_locked_bindings(app, seed_data)
    _install_object_info_double(monkeypatch)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(
                seed_data["clip_id"], seed=102,
                reference_ids=[
                    str(seed_data["image_nova_id"]), str(seed_data["image_theo_id"]),
                    str(seed_data["audio_nova_id"]), str(seed_data["audio_theo_id"]),
                ],
            ),
        )
    assert resp.status_code == 202, resp.text
    candidate = _get_candidate_for_clip(app, seed_data["clip_id"])
    snapshot = _reference_snapshot(candidate)
    assert snapshot, "candidate must carry a reference snapshot"
    for item in snapshot:
        staging = item.get("staging")
        assert staging is not None, "staging must not be null after the fix (reference_ids branch)"
        assert staging.get("destination_checksum") == item.get("checksum")
        assert staging.get("verified") is True

    voice = _voice_authority(candidate)
    assert voice.get("required_primary_voice_references") == 2
    assert voice.get("valid") is True


# ---------------------------------------------------------------------------
# Branch 3: direct references
# ---------------------------------------------------------------------------


def test_prepare_candidate_direct_references_branch_stages_references(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)
    _seed_locked_bindings(app, seed_data)
    _install_object_info_double(monkeypatch)

    with app.state.session_factory() as session:
        image_nova = session.get(Reference, seed_data["image_nova_id"])
        image_theo = session.get(Reference, seed_data["image_theo_id"])
        audio_nova = session.get(Reference, seed_data["audio_nova_id"])
        audio_theo = session.get(Reference, seed_data["audio_theo_id"])
        direct_references = [
            {"slot_kind": "PICTURE", "slot_index": 1, "input_path": image_nova.source_uri,
             "reference_id": str(image_nova.id), "reference_version": image_nova.version,
             "checksum": image_nova.checksum},
            {"slot_kind": "PICTURE", "slot_index": 2, "input_path": image_theo.source_uri,
             "reference_id": str(image_theo.id), "reference_version": image_theo.version,
             "checksum": image_theo.checksum},
            {"slot_kind": "AUDIO", "slot_index": 1, "input_path": audio_nova.source_uri,
             "reference_id": str(audio_nova.id), "reference_version": audio_nova.version,
             "checksum": audio_nova.checksum, "speaker_key": "nova", "is_primary_voice": True},
            {"slot_kind": "AUDIO", "slot_index": 2, "input_path": audio_theo.source_uri,
             "reference_id": str(audio_theo.id), "reference_version": audio_theo.version,
             "checksum": audio_theo.checksum, "speaker_key": "theo", "is_primary_voice": True},
        ]

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(seed_data["clip_id"], seed=103, references=direct_references),
        )
    assert resp.status_code == 202, resp.text
    candidate = _get_candidate_for_clip(app, seed_data["clip_id"])
    snapshot = _reference_snapshot(candidate)
    audio_items = [item for item in snapshot if item.get("slot_kind") == "AUDIO"]
    assert len(audio_items) == 2
    for item in audio_items:
        staging = item.get("staging")
        assert staging is not None, "staging must not be null after the fix (direct references branch)"
        assert staging.get("destination_checksum") == item.get("checksum")

    voice = _voice_authority(candidate)
    assert voice.get("required_primary_voice_references") == 2
    assert voice.get("valid") is True


# ---------------------------------------------------------------------------
# Fail-closed: checksum mismatch must still block
# ---------------------------------------------------------------------------


def test_prepare_candidate_staging_checksum_mismatch_fails_closed(tmp_path: Path) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)

    # Tamper the DB-recorded checksum so it no longer matches the real file
    # on disk -- stage_reference_injections must refuse to stage it, and
    # Candidate preparation must not proceed with empty/fabricated evidence.
    with app.state.session_factory() as session:
        audio_nova = session.get(Reference, seed_data["audio_nova_id"])
        audio_nova.checksum = "0" * 64
        session.commit()

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(
                seed_data["clip_id"], seed=104, reference_preset_id=str(seed_data["preset_id"]),
            ),
        )
    assert resp.status_code == 409, resp.text
    assert "checksum" in resp.text.lower()

    with app.state.session_factory() as session:
        count = session.scalar(
            select(Candidate).where(Candidate.clip_id == seed_data["clip_id"])
        )
        assert count is None, "no Candidate may be persisted when staging fails"


# ---------------------------------------------------------------------------
# NO_DIALOGUE regression
# ---------------------------------------------------------------------------


def test_prepare_candidate_no_dialogue_still_succeeds_after_staging_fix(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    seed_data = _seed_two_speaker_preset(app)
    _install_object_info_double(monkeypatch)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/planning/prepare-candidate",
            json=_prepare_body(
                seed_data["clip_id"], seed=105, dialogue=False,
                reference_preset_id=str(seed_data["preset_id"]),
            ),
        )
    assert resp.status_code == 202, resp.text
    candidate = _get_candidate_for_clip(app, seed_data["clip_id"])
    snapshot = _reference_snapshot(candidate)
    assert snapshot
    for item in snapshot:
        assert item.get("staging") is not None
    voice = _voice_authority(candidate)
    # No active speakers -> vacuously satisfied, not a failure.
    assert voice.get("required_primary_voice_references") == 0
    assert voice.get("valid") is True
