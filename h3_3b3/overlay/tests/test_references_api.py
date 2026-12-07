from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from h3_studio.db.models import (
    Act,
    Clip,
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Speaker,
    Subject,
    WorkflowProfile,
)
from h3_studio.domain.enums import (
    ClipStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    WorkflowMode,
)
from h3_studio.main import create_app
from h3_studio.production.candidate_recovery import RecoverySummary


def test_locked_reference_is_immutable_and_binding_requires_capability(
    settings, session, tmp_path: Path
):
    source = tmp_path / "subject.png"
    source.write_bytes(b"image")
    project = Project(name="References API", slug="references-api", settings_json={})
    profile = WorkflowProfile(
        project=project,
        key="start",
        display_name="Start",
        backend_key="comfyui",
        mode=WorkflowMode.START,
        capabilities_json={"picture_slots": 1, "audio_slots": 0},
    )
    session.add(project)
    session.commit()
    session.refresh(project)

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    app = create_app(settings, startup_recovery=no_recovery)
    with TestClient(app) as client:
        created = client.post(
            f"/api/v1/projects/{project.id}/references",
            json={"key": "subject", "media_type": "IMAGE", "source_uri": str(source)},
        )
        assert created.status_code == 201, created.text
        reference_id = created.json()["id"]
        assert (
            client.post(f"/api/v1/projects/{project.id}/references/{reference_id}/lock").status_code
            == 200
        )

        immutable = client.patch(
            f"/api/v1/projects/{project.id}/references/{reference_id}",
            json={"notes": "cannot change"},
        )
        assert immutable.status_code == 409

        binding = client.post(
            f"/api/v1/projects/{project.id}/references/{reference_id}/bindings",
            json={
                "workflow_profile_id": str(profile.id),
                "subject_key": "subject-1",
                "entity_label": "Character A",
                "slot_kind": "PICTURE",
                "slot_index": 1,
            },
        )
        assert binding.status_code == 200, binding.text

        unlock = client.post(f"/api/v1/projects/{project.id}/references/{reference_id}/unlock")
        assert unlock.status_code == 409


def test_cleared_preset_slot_can_be_reassigned_and_rejects_wrong_media_type(
    settings, session, tmp_path: Path
):
    source = tmp_path / "asset.png"
    source.write_bytes(b"image")
    project = Project(name="Slot lifecycle", slug="slot-lifecycle", settings_json={})
    preset = ReferencePreset(project=project, key="working", display_name="Working")
    session.add_all([project, preset])
    session.commit()

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0,
            reconciled=0,
            unresolved=0,
            interrupted=0,
            failed=0,
            items=(),
        )

    app = create_app(settings, startup_recovery=no_recovery)
    with TestClient(app) as client:
        created = client.post(
            f"/api/v1/projects/{project.id}/references",
            json={"key": "image", "media_type": "IMAGE", "source_uri": str(source)},
        )
        assert created.status_code == 201, created.text
        reference_id = created.json()["id"]
        member = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/presets/{preset.id}/members",
            json={"reference_id": reference_id, "slot_kind": "PICTURE", "slot_index": 1},
        )
        assert member.status_code == 201, member.text
        assert (
            client.delete(
                f"/api/v1/projects/{project.id}/reference-authority/presets/{preset.id}/members/{member.json()['id']}"
            ).status_code
            == 200
        )
        reassigned = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/presets/{preset.id}/members",
            json={"reference_id": reference_id, "slot_kind": "PICTURE", "slot_index": 1},
        )
        assert reassigned.status_code == 201, reassigned.text
        wrong_type = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/presets/{preset.id}/members",
            json={"reference_id": reference_id, "slot_kind": "AUDIO", "slot_index": 1},
        )
        assert wrong_type.status_code == 422, wrong_type.text


def test_clip_preflight_blocks_without_preset_and_uses_active_reference_preset(settings, session):
    project = Project(
        name="Preflight Project",
        slug="preflight-project",
        settings_json={},
    )
    episode = Episode(project=project, episode_number=1, title="Episode")
    Act(episode=episode, sequence_number=1, title="Act 1")
    clip = Clip(episode=episode, clip_index=1, status=ClipStatus.PROMPT_READY)
    session.add(project)
    session.commit()

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    app = create_app(settings, startup_recovery=no_recovery)
    with TestClient(app) as client:
        blocked = client.get(f"/api/v1/pipeline/clips/{clip.id}/preflight")
        assert blocked.status_code == 200, blocked.text
        blocked_body = blocked.json()
        assert blocked_body["ready"] is False
        assert any(
            item["status"] == "BLOCKED" and item["label"] == "Reference Preset"
            for item in blocked_body["checks"]
        )
        assert any(
            item["status"] == "READY"
            and item["label"] == "Workflow role"
            and item["detail"].startswith("START:")
            for item in blocked_body["checks"]
        )
        assert any(
            item["status"] == "NOT_APPLICABLE" and item["label"] == "Video Context"
            for item in blocked_body["checks"]
        )

        entity = Entity(
            project_id=project.id,
            key="character_a",
            display_name="Character A",
            entity_type="CHARACTER",
        )
        subject = Subject(
            project_id=project.id,
            entity=entity,
            key="subject_a",
            display_name="Subject A",
        )
        speaker = Speaker(
            project_id=project.id,
            entity=entity,
            subject=subject,
            key="spk_a",
            display_name="SPK_A",
        )
        picture = Reference(
            project_id=project.id,
            key="character_a_picture",
            media_type=ReferenceMediaType.IMAGE,
            source_uri="managed:test.png",
            managed_path="references/test.png",
            version=1,
            checksum="image",
            is_active=True,
            is_locked=True,
        )
        voice = Reference(
            project_id=project.id,
            key="character_a_voice",
            media_type=ReferenceMediaType.AUDIO,
            source_uri="managed:test.wav",
            managed_path="references/test.wav",
            version=1,
            checksum="audio",
            is_active=True,
            is_locked=True,
        )
        preset = ReferencePreset(
            project_id=project.id,
            key="main_cast",
            display_name="Main Cast",
            version=1,
            is_active=True,
            is_locked=True,
        )
        session.add_all([entity, subject, speaker, picture, voice, preset])
        session.flush()
        session.add_all(
            [
                ReferencePresetMember(
                    preset=preset,
                    reference=picture,
                    subject=subject,
                    slot_kind=ReferenceSlotKind.PICTURE,
                    slot_index=1,
                    role="CHARACTER_IDENTITY",
                ),
                ReferencePresetMember(
                    preset=preset,
                    reference=voice,
                    subject=subject,
                    speaker=speaker,
                    slot_kind=ReferenceSlotKind.AUDIO,
                    slot_index=1,
                    role="VOICE",
                    is_primary_voice=True,
                ),
            ]
        )
        session.commit()

        ready = client.get(f"/api/v1/pipeline/clips/{clip.id}/preflight")
        assert ready.status_code == 200, ready.text
        ready_body = ready.json()
        assert ready_body["ready"] is True
        assert any(
            item["status"] == "READY"
            and item["label"] == "Reference Preset"
            and "Main Cast" in item["detail"]
            for item in ready_body["checks"]
        )


def test_speaker_contract_and_confirmed_luca_mapping_recovery(settings, session, tmp_path: Path):
    project = Project(name="Recovery", slug="recovery", settings_json={})
    episode = Episode(project=project, episode_number=1, title="Recovery")
    session.add_all([project, episode])
    session.commit()
    image = tmp_path / "luca.png"
    audio = tmp_path / "luca.mp4"
    image.write_bytes(b"image")
    audio.write_bytes(b"audio")

    async def no_recovery(_application: object) -> RecoverySummary:
        return RecoverySummary(
            scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=()
        )

    app = create_app(settings, startup_recovery=no_recovery)
    with TestClient(app) as client:
        image_response = client.post(
            f"/api/v1/projects/{project.id}/references",
            json={"key": "luca_img", "media_type": "IMAGE", "source_uri": str(image)},
        )
        audio_response = client.post(
            f"/api/v1/projects/{project.id}/references",
            json={"key": "luca_aud", "media_type": "AUDIO", "source_uri": str(audio)},
        )
        assert image_response.status_code == 201
        assert audio_response.status_code == 201

        entity = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/entities",
            json={"key": "luca", "display_name": "Luca"},
        ).json()
        subject = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/subjects",
            json={
                "key": "luca",
                "display_name": "Luca",
                "entity_id": entity["id"],
            },
        ).json()
        speaker = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/speakers",
            json={"key": "s1", "display_name": "S1", "subject_id": subject["id"]},
        )
        assert speaker.status_code == 201, speaker.text
        assert speaker.json()["entity_id"] == entity["id"]

        recovered = client.post(
            f"/api/v1/projects/{project.id}/reference-authority/presets/recover-confirmed-mapping",
            json={
                "key": "luca-alberto-m5-locked",
                "display_name": "Luca / Alberto M5 Locked",
                "entries": [
                    {
                        "entity_key": "luca",
                        "entity_name": "Luca",
                        "subject_key": "luca",
                        "subject_name": "Luca",
                        "speaker_key": "s1",
                        "speaker_name": "S1",
                        "image_reference_key": "luca_img",
                        "audio_reference_key": "luca_aud",
                        "image_slot": 1,
                        "audio_slot": 1,
                    }
                ],
            },
        )
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["recovered"] is True

        authority = client.get(f"/api/v1/projects/{project.id}/reference-authority").json()
        preset = next(
            item for item in authority["presets"] if item["key"] == "luca-alberto-m5-locked"
        )
        assert preset["is_active"] is True
        assert preset["source"] == "RECOVERED_FROM_OPERATOR_CONFIRMED_REFERENCE_MAPPING"
        assert len(preset["members"]) == 2
