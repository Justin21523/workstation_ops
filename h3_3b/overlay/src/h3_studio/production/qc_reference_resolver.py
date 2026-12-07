"""Batch L2.5 Section 5 -- read-only QC reference resolution.

L2 found that ``face_identity``/``voice_embedding`` were reported
UNAVAILABLE ("locked character references are not configured") for real
historical Candidates purely because ``qc/worker.py::_reference_paths``
only reads a per-Candidate snapshot
(``candidate.workflow_snapshot_json["references"]``) -- when that snapshot
is empty (older Candidates, or any Candidate whose generation-time
snapshot never captured references), QC has no fallback and gives up, even
though the project's current authoritative reference presets/bindings
still exist and are perfectly resolvable.

This module adds that fallback: resolve identity/voice references from
the SAME authoritative structures production itself uses --
``ReferencePreset``/``ReferencePresetMember``/``Reference`` (the active,
locked preset) -- keyed by the Candidate's own ``ClipSpec.bindings``
(``SpeakerBinding.subject_key``/``speaker_key``/``picture_slot_indexes``/
``audio_slot_index``). Nothing here hardcodes a character name, a slot
number, or "Picture 1"/"Audio 1" -- every lookup is driven by whatever
keys/slots the Candidate's own ClipSpec declares.

Read-only: this module never writes to ``Reference``/``ReferencePreset``/
``ReferencePresetMember``/``ReferenceBinding``, never mutates a Candidate,
and is safe to call from the normal QC worker request-building path.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Candidate,
    Reference,
    ReferencePreset,
    ReferencePresetMember,
    Speaker,
    Subject,
)
from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.production.speaker_binding import SpeakerBinding, canonical_character_identity


def _resolve_active_preset(session: Session, project_id: uuid.UUID) -> ReferencePreset | None:
    return session.scalar(
        select(ReferencePreset)
        .where(
            ReferencePreset.project_id == project_id,
            ReferencePreset.is_active.is_(True),
        )
        .order_by(ReferencePreset.version.desc())
    )


def _resolve_reference_path(session: Session, reference_id: uuid.UUID, project_root: Path) -> str | None:
    reference = session.get(Reference, reference_id)
    if reference is None or not reference.is_active or not reference.managed_path:
        return None
    resolved = (project_root / reference.managed_path).expanduser().resolve()
    return resolved.as_posix() if resolved.is_file() else None


def resolve_authoritative_picture_references(
    session: Session,
    *,
    project_id: uuid.UUID,
    subject_key: str,
    picture_slot_indexes: tuple[int, ...],
    project_root: Path,
) -> tuple[str, ...]:
    """Resolve a character's locked reference image(s) via the active
    project preset -- ``Subject.key`` -> ``ReferencePresetMember`` (PICTURE,
    matching slot index) -> ``Reference.managed_path``."""
    if not picture_slot_indexes:
        return ()
    preset = _resolve_active_preset(session, project_id)
    if preset is None:
        return ()
    subject = session.scalar(
        select(Subject).where(Subject.project_id == project_id, Subject.key == subject_key)
    )
    if subject is None:
        return ()
    members = session.scalars(
        select(ReferencePresetMember).where(
            ReferencePresetMember.preset_id == preset.id,
            ReferencePresetMember.subject_id == subject.id,
            ReferencePresetMember.slot_kind == ReferenceSlotKind.PICTURE,
            ReferencePresetMember.slot_index.in_(picture_slot_indexes),
            ReferencePresetMember.is_active.is_(True),
        )
    ).all()
    paths = [
        path
        for member in members
        if (path := _resolve_reference_path(session, member.reference_id, project_root)) is not None
    ]
    return tuple(paths)


def resolve_authoritative_audio_reference(
    session: Session,
    *,
    project_id: uuid.UUID,
    speaker_key: str,
    audio_slot_index: int,
    project_root: Path,
) -> str | None:
    """Resolve a character's locked voice reference via the active project
    preset -- ``Speaker.key`` -> ``ReferencePresetMember`` (AUDIO, matching
    slot index) -> ``Reference.managed_path``."""
    preset = _resolve_active_preset(session, project_id)
    if preset is None:
        return None
    speaker = session.scalar(
        select(Speaker).where(Speaker.project_id == project_id, Speaker.key == speaker_key)
    )
    if speaker is None:
        return None
    member = session.scalar(
        select(ReferencePresetMember).where(
            ReferencePresetMember.preset_id == preset.id,
            ReferencePresetMember.speaker_id == speaker.id,
            ReferencePresetMember.slot_kind == ReferenceSlotKind.AUDIO,
            ReferencePresetMember.slot_index == audio_slot_index,
            ReferencePresetMember.is_active.is_(True),
        )
    )
    if member is None:
        return None
    return _resolve_reference_path(session, member.reference_id, project_root)


def resolve_qc_reference_paths(session: Session, candidate: Candidate, project_root: Path) -> tuple[str, ...]:
    """Combined picture+audio reference paths for every character bound on
    this Candidate's ClipSpec, via the authoritative active preset. Used as
    the fallback when the Candidate's own generation-time snapshot
    (``workflow_snapshot_json["references"]``) is empty -- never required
    to duplicate what the project's locked bindings already provide."""
    clip = candidate.clip
    if clip is None:
        return ()
    project_id = clip.episode.project_id
    raw_bindings = (candidate.clip_spec_json or {}).get("bindings") or []
    paths: list[str] = []
    for item in raw_bindings:
        if not isinstance(item, dict):
            continue
        try:
            binding = SpeakerBinding.model_validate(item)
        except (TypeError, ValueError):
            continue
        paths.extend(
            resolve_authoritative_picture_references(
                session,
                project_id=project_id,
                subject_key=binding.subject_key or binding.character_label,
                picture_slot_indexes=binding.picture_slot_indexes,
                project_root=project_root,
            )
        )
        audio_path = resolve_authoritative_audio_reference(
            session,
            project_id=project_id,
            speaker_key=binding.speaker_key,
            audio_slot_index=binding.audio_slot_index,
            project_root=project_root,
        )
        if audio_path is not None:
            paths.append(audio_path)
    return tuple(paths)


def resolve_qc_reference_paths_for_character(
    session: Session, candidate: Candidate, project_root: Path, *, character_identity: str
) -> tuple[tuple[str, ...], str | None]:
    """Same resolution, scoped to exactly one expected character -- used by
    qualification to obtain genuine per-character same-vs-different-
    reference comparisons (Sections 6-8), never mixing every bound
    character's references into one combined similarity pool."""
    clip = candidate.clip
    if clip is None:
        return (), None
    project_id = clip.episode.project_id
    raw_bindings = (candidate.clip_spec_json or {}).get("bindings") or []
    for item in raw_bindings:
        if not isinstance(item, dict):
            continue
        try:
            binding = SpeakerBinding.model_validate(item)
        except (TypeError, ValueError):
            continue
        if canonical_character_identity(binding) != character_identity:
            continue
        picture_paths = resolve_authoritative_picture_references(
            session,
            project_id=project_id,
            subject_key=binding.subject_key or binding.character_label,
            picture_slot_indexes=binding.picture_slot_indexes,
            project_root=project_root,
        )
        audio_path = resolve_authoritative_audio_reference(
            session,
            project_id=project_id,
            speaker_key=binding.speaker_key,
            audio_slot_index=binding.audio_slot_index,
            project_root=project_root,
        )
        return picture_paths, audio_path
    return (), None


def resolve_all_active_speaker_audio_references(
    session: Session, *, project_id: uuid.UUID, project_root: Path
) -> dict[str, str]:
    """Batch L2.6B Section 8: every active project Speaker's resolved
    voice reference, keyed by ``Speaker.key`` -- the N-way competition set
    a turn's observed speech must be compared against. Never hardcodes a
    speaker count or name; whatever Speakers the active preset actually
    binds to an AUDIO slot are returned."""
    preset = _resolve_active_preset(session, project_id)
    if preset is None:
        return {}
    members = session.scalars(
        select(ReferencePresetMember).where(
            ReferencePresetMember.preset_id == preset.id,
            ReferencePresetMember.slot_kind == ReferenceSlotKind.AUDIO,
            ReferencePresetMember.is_active.is_(True),
            ReferencePresetMember.speaker_id.is_not(None),
        )
    ).all()
    result: dict[str, str] = {}
    for member in members:
        speaker = session.get(Speaker, member.speaker_id)
        if speaker is None or speaker.project_id != project_id:
            continue
        path = _resolve_reference_path(session, member.reference_id, project_root)
        if path is not None:
            result[speaker.key] = path
    return result


def resolve_all_active_subject_picture_references(
    session: Session, *, project_id: uuid.UUID, project_root: Path
) -> dict[str, tuple[str, ...]]:
    """Same as ``resolve_all_active_speaker_audio_references`` but for
    every active project Subject's PICTURE reference(s) -- the N-way
    competition set a face detection must be compared against, keyed by
    ``Subject.key``."""
    preset = _resolve_active_preset(session, project_id)
    if preset is None:
        return {}
    members = session.scalars(
        select(ReferencePresetMember).where(
            ReferencePresetMember.preset_id == preset.id,
            ReferencePresetMember.slot_kind == ReferenceSlotKind.PICTURE,
            ReferencePresetMember.is_active.is_(True),
            ReferencePresetMember.subject_id.is_not(None),
        )
    ).all()
    result: dict[str, list[str]] = {}
    for member in members:
        subject = session.get(Subject, member.subject_id)
        if subject is None or subject.project_id != project_id:
            continue
        path = _resolve_reference_path(session, member.reference_id, project_root)
        if path is not None:
            result.setdefault(subject.key, []).append(path)
    return {key: tuple(paths) for key, paths in result.items()}
