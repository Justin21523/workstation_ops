"""Authoritative, generic Subject/Speaker/ReferencePreset resolution."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Entity,
    Episode,
    Project,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Speaker,
    Subject,
)
from h3_studio.domain.enums import ReferenceMediaType, ReferenceSlotKind
from h3_studio.workflows.injector import ReferenceInjection


class ReferenceAuthorityError(ValueError):
    """Raised when an identity/reference graph cannot be used for production."""


class ReferencePresetReadiness(BaseModel):
    model_config = ConfigDict(frozen=True)

    preset_id: uuid.UUID
    status: Literal["PASS", "WARNING", "BLOCKING", "PARTIAL"]
    issues: tuple[str, ...]
    warnings: tuple[str, ...]
    slot_usage: dict[str, int]
    identity_coverage: int
    speaker_coverage: int
    voice_coverage: int
    locked_references: int


class SpeakerResolution(BaseModel):
    model_config = ConfigDict(frozen=True)

    speaker_key: str
    speaker_id: uuid.UUID
    subject_key: str
    entity_key: str
    voice_reference_id: uuid.UUID
    voice_reference_version: int
    voice_checksum: str | None
    audio_slot: int
    identity_reference_ids: tuple[uuid.UUID, ...]


def resolve_effective_reference_preset(
    session: Session,
    project_id: uuid.UUID,
    *,
    episode: Episode | None = None,
) -> ReferencePreset:
    """Return the Project's production preset authority.

    The Project setting stores a stable preset key.  If older data has no
    setting yet, fall back to the newest active preset for compatibility.
    """

    project = session.get(Project, project_id)
    if project is None:
        raise ReferenceAuthorityError("project does not exist")
    settings = dict(project.settings_json or {})
    episode_settings = dict(episode.settings_json or {}) if episode is not None else {}
    default_key = episode_settings.get("default_reference_preset_id")
    if not default_key:
        default_key = settings.get("default_reference_preset") or settings.get(
            "default_reference_preset_id"
        )
    query = select(ReferencePreset).where(
        ReferencePreset.project_id == project_id,
        ReferencePreset.is_active.is_(True),
    )
    if isinstance(default_key, str) and default_key.strip():
        predicate = (
            ReferencePreset.id == default_key
            if isinstance(default_key, uuid.UUID)
            else ReferencePreset.key == default_key.strip()
        )
        try:
            if not isinstance(default_key, uuid.UUID):
                predicate = ReferencePreset.id == uuid.UUID(str(default_key))
        except ValueError:
            predicate = ReferencePreset.key == str(default_key).strip()
        preset = session.scalar(
            query.where(predicate).order_by(ReferencePreset.version.desc()).limit(1)
        )
        if preset is not None:
            return preset
    preset = session.scalar(query.order_by(ReferencePreset.updated_at.desc()).limit(1))
    if preset is None:
        raise ReferenceAuthorityError("no active Reference Preset is configured")
    return preset


def resolve_reference_preset_source(
    session: Session,
    project_id: uuid.UUID,
    *,
    episode: Episode | None = None,
) -> tuple[ReferencePreset, Literal["EPISODE_OVERRIDE", "PROJECT_DEFAULT", "ACTIVE_FALLBACK"]]:
    """Resolve a preset and preserve why it was selected for read models."""
    project = session.get(Project, project_id)
    if project is None:
        raise ReferenceAuthorityError("project does not exist")
    episode_key = (
        (episode.settings_json or {}).get("default_reference_preset_id") if episode else None
    )
    project_settings = dict(project.settings_json or {})
    project_key = project_settings.get("default_reference_preset") or project_settings.get(
        "default_reference_preset_id"
    )
    preset = resolve_effective_reference_preset(session, project_id, episode=episode)

    def selects(key: object) -> bool:
        if not key:
            return False
        return str(key) in {str(preset.id), preset.key}

    if selects(episode_key):
        return preset, "EPISODE_OVERRIDE"
    if selects(project_key):
        return preset, "PROJECT_DEFAULT"
    return preset, "ACTIVE_FALLBACK"


def _members(session: Session, preset_id: uuid.UUID) -> list[ReferencePresetMember]:
    return list(
        session.scalars(
            select(ReferencePresetMember)
            .where(
                ReferencePresetMember.preset_id == preset_id,
                ReferencePresetMember.is_active.is_(True),
            )
            .order_by(ReferencePresetMember.slot_kind, ReferencePresetMember.slot_index)
        ).all()
    )


def production_speaker_bindings(
    session: Session,
    preset: ReferencePreset,
) -> tuple[dict[str, Any], ...]:
    """Return deterministic planner bindings derived from the locked preset.

    The planner is allowed to name a logical speaker, but it must never pick a
    Subject, Picture, or Audio slot.  This projection is the bridge between
    the database authority graph and the executable ``SpeakerBinding`` model.
    Slots are taken from ``ReferencePresetMember`` rather than row order or
    LLM output, and every speaker must have exactly one primary voice and at
    least one picture identity.
    """

    readiness = validate_reference_preset(session, preset)
    if readiness.status == "BLOCKING":
        raise ReferenceAuthorityError("; ".join(readiness.issues))

    # LF2-R4T-F16: Derive visual subject_index from authoritative PICTURE
    # slot_index, NEVER from Speaker UUID lexical sorting.
    members = _members(session, preset.id)
    speaker_members = [
        m for m in members
        if m.is_active and m.speaker_id is not None
    ]
    subject_picture_slots: dict[uuid.UUID, int] = {}
    for m in members:
        if (
            m.is_active
            and m.slot_kind is ReferenceSlotKind.PICTURE
            and m.subject_id is not None
            and (m.subject_id not in subject_picture_slots or m.slot_index < subject_picture_slots[m.subject_id])
        ):
            subject_picture_slots[m.subject_id] = m.slot_index

    unique_speaker_ids = {m.speaker_id for m in speaker_members}
    speaker_objects = [session.get(Speaker, sid) for sid in unique_speaker_ids]
    valid_speakers = [spk for spk in speaker_objects if spk is not None]
    if len(valid_speakers) != len(unique_speaker_ids):
        raise ReferenceAuthorityError("speaker mapping is missing")

    # Order speakers primarily by visual picture slot of their subject, secondarily by key
    speakers = [
        spk.id for spk in sorted(
            valid_speakers,
            key=lambda spk: (
                subject_picture_slots.get(spk.subject_id, 999999),
                spk.key,
            ),
        )
    ]
    result: list[dict[str, Any]] = []
    for subject_index, speaker_id in enumerate(speakers, 1):
        speaker = session.get(Speaker, speaker_id)
        if speaker is None:
            raise ReferenceAuthorityError(f"speaker mapping is missing: {speaker_id}")
        resolution = resolve_speaker(session, preset, speaker.key)
        picture_slots = tuple(
            sorted(
                member.slot_index
                for member in members
                if member.subject_id == speaker.subject_id
                and member.slot_kind is ReferenceSlotKind.PICTURE
                and member.is_active
            )
        )
        if not picture_slots:
            raise ReferenceAuthorityError(
                f"ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY: {speaker.key}"
            )
        result.append(
            {
                "speaker_key": resolution.speaker_key,
                "subject_index": subject_index,
                "character_label": resolution.entity_key,
                "subject_key": resolution.subject_key,
                "entity_key": resolution.entity_key,
                "picture_slot_indexes": picture_slots,
                "audio_slot_index": resolution.audio_slot,
                "subject_id": str(speaker.subject_id),
                "entity_id": str(speaker.entity_id),
                "speaker_id": str(speaker.id),
                "voice_reference_id": str(resolution.voice_reference_id),
                "voice_reference_version": resolution.voice_reference_version,
                "voice_checksum": resolution.voice_checksum,
            }
        )
    return tuple(result)


def reference_preset_injections(
    session: Session,
    preset: ReferencePreset,
) -> tuple[ReferenceInjection, ...]:
    """Resolve exact preset slot assignments to workflow injector inputs."""

    readiness = validate_reference_preset(session, preset)
    if readiness.status == "BLOCKING":
        raise ReferenceAuthorityError("; ".join(readiness.issues))
    injections: list[ReferenceInjection] = []
    seen: set[tuple[ReferenceSlotKind, int]] = set()
    for member in _members(session, preset.id):
        slot = (member.slot_kind, member.slot_index)
        if slot in seen:
            raise ReferenceAuthorityError(
                f"duplicate slot: {member.slot_kind.value} {member.slot_index}"
            )
        seen.add(slot)
        reference = session.get(Reference, member.reference_id)
        if reference is None:
            raise ReferenceAuthorityError("preset member reference does not exist")
        if not reference.is_active or not reference.is_locked:
            raise ReferenceAuthorityError(f"reference must be active and locked: {reference.key}")
        input_path = reference.managed_path or reference.source_uri
        if not input_path:
            raise ReferenceAuthorityError(f"reference has no usable media path: {reference.key}")
        injections.append(
            ReferenceInjection(
                slot_kind=member.slot_kind,
                slot_index=member.slot_index,
                input_path=input_path,
                reference_id=str(reference.id),
                reference_version=reference.version,
                checksum=reference.checksum,
                role=member.role,
                subject_id=str(member.subject_id) if member.subject_id else None,
                subject_key=member.subject.key if member.subject else None,
                entity_id=(
                    str(member.subject.entity_id)
                    if member.subject is not None
                    else str(member.speaker.entity_id)
                    if member.speaker is not None
                    else None
                ),
                entity_key=(
                    member.subject.entity.key
                    if member.subject is not None
                    else member.speaker.entity.key
                    if member.speaker is not None
                    else None
                ),
                speaker_id=str(member.speaker_id) if member.speaker_id else None,
                speaker_key=member.speaker.key if member.speaker else None,
                is_primary_voice=member.is_primary_voice,
                is_auxiliary=(
                    member.speaker_id is None
                    and member.role.upper() in {"AUXILIARY", "AMBIENCE", "MUSIC", "SFX"}
                ),
            )
        )
    if not injections:
        raise ReferenceAuthorityError("Reference Preset has no active slot assignments")
    return tuple(injections)


def validate_clip_spec_speaker_authority(
    session: Session,
    preset: ReferencePreset,
    spec: Any,
) -> None:
    """Block generation when ClipSpec speakers conflict with reference authority."""

    dialogue_turns = getattr(spec, "dialogue_turns", ())
    active_speakers = tuple(
        dict.fromkeys(getattr(turn, "speaker_key", "") for turn in dialogue_turns)
    )
    for speaker_key in active_speakers:
        if not speaker_key:
            raise ReferenceAuthorityError("dialogue turn has no speaker id")
        resolution = resolve_speaker(session, preset, speaker_key)
        binding = next(
            (item for item in getattr(spec, "bindings", ()) if item.speaker_key == speaker_key),
            None,
        )
        if binding is None:
            raise ReferenceAuthorityError(f"ClipSpec is missing speaker binding: {speaker_key}")
        character_label = str(getattr(binding, "character_label", "")).strip()
        if character_label and character_label not in {
            resolution.entity_key,
            resolution.subject_key,
            speaker_key,
        }:
            entity = session.scalar(
                select(Entity).where(
                    Entity.project_id == preset.project_id,
                    Entity.key == resolution.entity_key,
                )
            )
            allowed_display = entity.display_name if entity else resolution.entity_key
            if character_label != allowed_display:
                raise ReferenceAuthorityError(
                    f"LLM speaker identity differs from locked reference: {speaker_key}"
                )


def validate_reference_preset(
    session: Session,
    preset: ReferencePreset,
    *,
    picture_slots: int = 9,
    video_slots: int = 3,
    audio_slots: int = 3,
    paired_video_audio_slots: int = 0,
) -> ReferencePresetReadiness:
    members = _members(session, preset.id)
    issues: list[str] = []
    warnings: list[str] = []
    usage: dict[str, int] = defaultdict(int)
    references: dict[uuid.UUID, Reference] = {}
    subjects: dict[uuid.UUID, Subject] = {}
    speakers: dict[uuid.UUID, Speaker] = {}
    for member in members:
        usage[member.slot_kind.value] += 1
        reference = session.get(Reference, member.reference_id)
        if reference is None or reference.project_id != preset.project_id:
            issues.append(f"reference missing or belongs to another project: {member.reference_id}")
            continue
        references[member.reference_id] = reference
        if not reference.is_active:
            issues.append(f"inactive reference cannot be used: {reference.key}")
        if not reference.is_locked:
            issues.append(f"required reference is not locked: {reference.key}")
        if member.slot_index > _slot_limit(
            member.slot_kind, picture_slots, video_slots, audio_slots, paired_video_audio_slots
        ):
            issues.append(f"unsupported {member.slot_kind.value} slot: {member.slot_index}")
        if (
            member.slot_kind is ReferenceSlotKind.PICTURE
            and reference.media_type is not ReferenceMediaType.IMAGE
        ):
            issues.append(f"picture slot requires IMAGE media: {reference.key}")
        elif (
            member.slot_kind is ReferenceSlotKind.AUDIO
            and reference.media_type is not ReferenceMediaType.AUDIO
        ):
            issues.append(f"audio slot requires standalone AUDIO media: {reference.key}")
        elif (
            member.slot_kind is ReferenceSlotKind.VIDEO
            and reference.media_type is not ReferenceMediaType.VIDEO
        ):
            issues.append(f"video slot requires VIDEO media: {reference.key}")
        elif member.slot_kind is ReferenceSlotKind.VIDEO_AUDIO:
            if paired_video_audio_slots == 0:
                issues.append("paired video/audio is PARTIAL and has no production-supported slots")
            elif reference.media_type is not ReferenceMediaType.VIDEO_AUDIO:
                issues.append(f"paired slot requires PAIRED_VIDEO_AUDIO media: {reference.key}")
        if member.subject_id is not None:
            subject = session.get(Subject, member.subject_id)
            if subject is None or subject.project_id != preset.project_id:
                issues.append(f"subject mapping is invalid: {member.subject_id}")
            else:
                subjects[subject.id] = subject
        if member.speaker_id is not None:
            speaker = session.get(Speaker, member.speaker_id)
            if speaker is None or speaker.project_id != preset.project_id:
                issues.append(f"speaker mapping is invalid: {member.speaker_id}")
            else:
                speakers[speaker.id] = speaker
                if member.subject_id != speaker.subject_id:
                    issues.append(f"speaker/subject mismatch for {speaker.key}")
                mapped_subject = subjects.get(member.subject_id) if member.subject_id else None
                if mapped_subject is not None and speaker.entity_id != mapped_subject.entity_id:
                    issues.append(f"speaker/entity mismatch for {speaker.key}")
    for speaker in session.scalars(
        select(Speaker).where(Speaker.project_id == preset.project_id)
    ).all():
        speakers.setdefault(speaker.id, speaker)
    by_slot: set[tuple[ReferenceSlotKind, int]] = set()
    for member in members:
        slot = (member.slot_kind, member.slot_index)
        if slot in by_slot:
            issues.append(f"duplicate slot: {member.slot_kind.value} {member.slot_index}")
        by_slot.add(slot)
    voice_by_speaker: dict[uuid.UUID, list[ReferencePresetMember]] = defaultdict(list)
    for member in members:
        if (
            member.speaker_id is not None
            and (member.is_primary_voice or member.role.upper() in {"VOICE", "GENERAL_AUDIO"})
            and member.slot_kind in {ReferenceSlotKind.AUDIO, ReferenceSlotKind.VIDEO_AUDIO}
        ):
            voice_by_speaker[member.speaker_id].append(member)
    for speaker_id, speaker in speakers.items():
        voices = voice_by_speaker.get(speaker_id, [])
        if not voices:
            issues.append(f"speaker has no primary voice reference: {speaker.key}")
        elif len(voices) > 1:
            issues.append(f"speaker has multiple primary voices: {speaker.key}")
    identity_subjects = {member.subject_id for member in members if member.subject_id is not None}
    for subject_id in identity_subjects:
        if not any(
            member.subject_id == subject_id and member.slot_kind is ReferenceSlotKind.PICTURE
            for member in members
        ):
            issues.append(f"subject has no picture identity reference: {subject_id}")
    if usage.get(ReferenceSlotKind.VIDEO_AUDIO.value, 0) and paired_video_audio_slots == 0:
        warnings.append(
            "paired video/audio capability is unavailable until injector support is proven"
        )
    if not members:
        warnings.append("preset has no active members")
    status: Literal["PASS", "WARNING", "BLOCKING", "PARTIAL"] = (
        "BLOCKING" if issues else "WARNING" if warnings else "PASS"
    )
    return ReferencePresetReadiness(
        preset_id=preset.id,
        status=status,
        issues=tuple(dict.fromkeys(issues)),
        warnings=tuple(dict.fromkeys(warnings)),
        slot_usage=dict(usage),
        identity_coverage=len(identity_subjects),
        speaker_coverage=len(speakers),
        voice_coverage=sum(
            1 for speaker_id in speakers if len(voice_by_speaker.get(speaker_id, [])) == 1
        ),
        locked_references=sum(1 for reference in references.values() if reference.is_locked),
    )


def resolve_speaker(
    session: Session, preset: ReferencePreset, speaker_key: str
) -> SpeakerResolution:
    speaker = session.scalar(
        select(Speaker).where(Speaker.project_id == preset.project_id, Speaker.key == speaker_key)
    )
    if speaker is None:
        raise ReferenceAuthorityError(f"speaker does not exist: {speaker_key}")
    members = _members(session, preset.id)
    voice_members = [
        item
        for item in members
        if item.speaker_id == speaker.id
        and (item.is_primary_voice or item.role.upper() in {"VOICE", "GENERAL_AUDIO"})
    ]
    if len(voice_members) != 1:
        raise ReferenceAuthorityError(
            f"speaker must resolve to exactly one primary voice: {speaker_key}"
        )
    voice = session.get(Reference, voice_members[0].reference_id)
    subject = session.get(Subject, speaker.subject_id)
    entity = session.get(Entity, speaker.entity_id)
    if (
        voice is None
        or subject is None
        or entity is None
        or not voice.is_active
        or not voice.is_locked
    ):
        raise ReferenceAuthorityError(
            f"speaker voice binding is not production-ready: {speaker_key}"
        )
    identity_ids = tuple(
        item.reference_id
        for item in members
        if item.subject_id == subject.id and item.slot_kind is ReferenceSlotKind.PICTURE
    )
    if not identity_ids:
        raise ReferenceAuthorityError(f"speaker subject has no picture identity: {speaker_key}")
    return SpeakerResolution(
        speaker_key=speaker.key,
        speaker_id=speaker.id,
        subject_key=subject.key,
        entity_key=entity.key,
        voice_reference_id=voice.id,
        voice_reference_version=voice.version,
        voice_checksum=voice.checksum,
        audio_slot=voice_members[0].slot_index,
        identity_reference_ids=identity_ids,
    )


def reference_preset_snapshot(session: Session, preset: ReferencePreset) -> dict[str, Any]:
    readiness = validate_reference_preset(session, preset)
    if readiness.status == "BLOCKING":
        raise ReferenceAuthorityError("; ".join(readiness.issues))
    snapshot_members: list[dict[str, Any]] = []
    for member in _members(session, preset.id):
        reference = session.get(Reference, member.reference_id)
        if reference is None:
            raise ReferenceAuthorityError("preset member reference does not exist")
        snapshot_members.append(
            {
                "reference_id": str(reference.id),
                "reference_key": reference.key,
                "reference_version": reference.version,
                "checksum": reference.checksum,
                "media_type": reference.media_type.value,
                "slot_kind": member.slot_kind.value,
                "slot_index": member.slot_index,
                "role": member.role,
                "subject_id": str(member.subject_id) if member.subject_id else None,
                "subject_key": member.subject.key if member.subject else None,
                "entity_id": (
                    str(member.subject.entity_id)
                    if member.subject is not None
                    else str(member.speaker.entity_id)
                    if member.speaker is not None
                    else None
                ),
                "entity_key": (
                    member.subject.entity.key
                    if member.subject is not None
                    else member.speaker.entity.key
                    if member.speaker is not None
                    else None
                ),
                "speaker_id": str(member.speaker_id) if member.speaker_id else None,
                "speaker_key": member.speaker.key if member.speaker else None,
                "is_primary_voice": member.is_primary_voice,
                "is_locked": reference.is_locked,
                "is_active": member.is_active and reference.is_active,
                "is_auxiliary": (
                    member.speaker_id is None
                    and member.role.upper() in {"AUXILIARY", "AMBIENCE", "MUSIC", "SFX"}
                ),
            }
        )
    return {
        "preset_id": str(preset.id),
        "preset_key": preset.key,
        "preset_version": preset.version,
        "members": snapshot_members,
    }


def _slot_limit(
    kind: ReferenceSlotKind, pictures: int, videos: int, audios: int, paired: int
) -> int:
    return {
        ReferenceSlotKind.PICTURE: pictures,
        ReferenceSlotKind.VIDEO: videos,
        ReferenceSlotKind.AUDIO: audios,
        ReferenceSlotKind.VIDEO_AUDIO: paired,
    }[kind]
