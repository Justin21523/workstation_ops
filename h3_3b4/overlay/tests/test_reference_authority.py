from __future__ import annotations

import uuid

from sqlalchemy import select

from h3_studio.db.models import (
    Entity,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Speaker,
    Subject,
)
from h3_studio.domain.enums import ReferenceMediaType, ReferenceSlotKind
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    reference_preset_snapshot,
    resolve_speaker,
    validate_reference_preset,
)


def _generic_graph(session):
    project = Project(name="Generic", slug=f"generic-{uuid.uuid4().hex}", settings_json={})
    entity_a = Entity(project=project, key="entity_a", display_name="Character A")
    entity_b = Entity(project=project, key="entity_b", display_name="Character B")
    subject_a = Subject(project=project, entity=entity_a, key="subject_a", display_name="Subject A")
    subject_b = Subject(project=project, entity=entity_b, key="subject_b", display_name="Subject B")
    speaker_a = Speaker(
        project=project,
        subject=subject_a,
        entity=entity_a,
        key="speaker_a",
        display_name="Speaker A",
    )
    speaker_b = Speaker(
        project=project,
        subject=subject_b,
        entity=entity_b,
        key="speaker_b",
        display_name="Speaker B",
    )
    image_a = Reference(
        project=project,
        key="image_a",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:image_a",
        version=1,
        checksum="ia",
        is_locked=True,
    )
    image_a_detail = Reference(
        project=project,
        key="image_a_detail",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:image_a_detail",
        version=1,
        checksum="iad",
        is_locked=True,
    )
    image_b = Reference(
        project=project,
        key="image_b",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:image_b",
        version=1,
        checksum="ib",
        is_locked=True,
    )
    audio_a = Reference(
        project=project,
        key="audio_a",
        media_type=ReferenceMediaType.AUDIO,
        source_uri="managed:audio_a",
        version=1,
        checksum="aa",
        is_locked=True,
    )
    audio_b = Reference(
        project=project,
        key="audio_b",
        media_type=ReferenceMediaType.AUDIO,
        source_uri="managed:audio_b",
        version=1,
        checksum="ab",
        is_locked=True,
    )
    motion = Reference(
        project=project,
        key="motion",
        media_type=ReferenceMediaType.VIDEO,
        source_uri="managed:motion",
        version=1,
        checksum="m",
        is_locked=True,
    )
    preset = ReferencePreset(
        project=project, key="generic_default", display_name="Generic Default", version=1
    )
    session.add_all(
        [
            project,
            entity_a,
            entity_b,
            subject_a,
            subject_b,
            speaker_a,
            speaker_b,
            image_a,
            image_a_detail,
            image_b,
            audio_a,
            audio_b,
            motion,
            preset,
        ]
    )
    session.flush()
    session.add_all(
        [
            ReferencePresetMember(
                preset=preset,
                reference=image_a,
                subject=subject_a,
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=1,
                role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset,
                reference=image_a_detail,
                subject=subject_a,
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=3,
                role="WARDROBE",
            ),
            ReferencePresetMember(
                preset=preset,
                reference=image_b,
                subject=subject_b,
                slot_kind=ReferenceSlotKind.PICTURE,
                slot_index=2,
                role="CHARACTER_IDENTITY",
            ),
            ReferencePresetMember(
                preset=preset,
                reference=audio_a,
                subject=subject_a,
                speaker=speaker_a,
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=1,
                role="VOICE",
                is_primary_voice=True,
            ),
            ReferencePresetMember(
                preset=preset,
                reference=audio_b,
                subject=subject_b,
                speaker=speaker_b,
                slot_kind=ReferenceSlotKind.AUDIO,
                slot_index=2,
                role="VOICE",
                is_primary_voice=True,
            ),
            ReferencePresetMember(
                preset=preset,
                reference=motion,
                slot_kind=ReferenceSlotKind.VIDEO,
                slot_index=1,
                role="MOTION",
            ),
        ]
    )
    session.commit()
    return project, preset, speaker_a, image_a


def test_generic_identity_graph_supports_multiple_images_and_non_subject_video(session):
    _project, preset, speaker, _image = _generic_graph(session)
    readiness = validate_reference_preset(session, preset)

    assert readiness.status == "PASS"
    assert readiness.slot_usage == {"PICTURE": 3, "AUDIO": 2, "VIDEO": 1}
    resolved = resolve_speaker(session, preset, speaker.key)
    assert resolved.entity_key == "entity_a"
    assert resolved.subject_key == "subject_a"
    assert resolved.audio_slot == 1
    assert len(resolved.identity_reference_ids) == 2


def test_missing_or_competing_voice_is_blocking(session):
    _project, preset, speaker, image = _generic_graph(session)
    voice = session.scalar(select(Reference).where(Reference.key == "audio_a"))
    assert voice is not None
    member = session.scalar(
        select(ReferencePresetMember).where(
            ReferencePresetMember.preset_id == preset.id,
            ReferencePresetMember.reference_id == voice.id,
        )
    )
    assert member is not None
    member.is_active = False
    session.commit()
    readiness = validate_reference_preset(session, preset)
    assert readiness.status == "BLOCKING"
    assert any("no primary voice" in issue for issue in readiness.issues)
    try:
        resolve_speaker(session, preset, speaker.key)
    except ReferenceAuthorityError as exc:
        assert "exactly one" in str(exc)
    else:
        raise AssertionError("unbound speaker unexpectedly resolved")
    assert image.is_locked


def test_snapshot_freezes_explicit_slot_and_version_evidence(session):
    _project, preset, _speaker, image = _generic_graph(session)
    snapshot = reference_preset_snapshot(session, preset)
    image.version = 2
    image.checksum = "changed"
    session.commit()
    image_member = next(item for item in snapshot["members"] if item["reference_key"] == "image_a")
    assert image_member["reference_version"] == 1
    assert image_member["checksum"] == "ia"


def test_reference_components_crud_and_delete_safety(session) -> None:
    project = Project(name="Safety Test", slug="safety-test", settings_json={})
    entity = Entity(project=project, key="luca", display_name="Luca")
    subject = Subject(project=project, entity=entity, key="luca_sub", display_name="Luca Subject")
    speaker = Speaker(
        project=project, subject=subject, entity=entity, key="luca_spk", display_name="Luca Speaker"
    )

    ref_v1 = Reference(
        project=project,
        key="luca_img",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:luca_img.v1",
        version=1,
        checksum="v1_md5",
        is_locked=True,
    )
    ref_v2 = Reference(
        project=project,
        key="luca_img",
        media_type=ReferenceMediaType.IMAGE,
        source_uri="managed:luca_img.v2",
        version=2,
        checksum="v2_md5",
        is_locked=False,
    )

    preset = ReferencePreset(project=project, key="main_cast", display_name="Main Cast", version=1)

    session.add_all([project, entity, subject, speaker, ref_v1, ref_v2, preset])
    session.flush()

    member = ReferencePresetMember(
        preset=preset,
        reference=ref_v1,
        subject=subject,
        speaker=speaker,
        slot_kind=ReferenceSlotKind.PICTURE,
        slot_index=1,
        role="CHARACTER_IDENTITY",
    )
    session.add(member)
    session.commit()

    has_member = session.scalar(
        select(ReferencePresetMember)
        .where(
            (ReferencePresetMember.subject_id == subject.id)
            | (ReferencePresetMember.speaker_id == speaker.id)
        )
        .limit(1)
    )
    assert has_member is not None

    project.settings_json = {"default_reference_preset": preset.key}
    session.commit()
    assert project.settings_json.get("default_reference_preset") == preset.key

    is_default = project.settings_json.get("default_reference_preset") == preset.key
    assert is_default is True

    project.settings_json = {}
    session.commit()
    is_default = project.settings_json.get("default_reference_preset") == preset.key
    assert is_default is False

    session.delete(member)
    session.commit()

    fresh_ref = session.get(Reference, ref_v1.id)
    assert fresh_ref is not None
    assert fresh_ref.key == "luca_img"
