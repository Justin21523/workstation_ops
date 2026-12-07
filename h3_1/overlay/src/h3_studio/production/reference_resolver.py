from __future__ import annotations

import uuid
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Reference, ReferenceBinding, WorkflowProfile
from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.planning.schemas import ClipSpec
from h3_studio.workflows.injector import ReferenceInjection


class ReferenceResolutionError(ValueError):
    """Raised when a reference cannot be used as production authority."""


def validate_locked_speaker_graph(
    session: Session,
    *,
    project_id: uuid.UUID,
    workflow_profile_id: uuid.UUID,
    spec: ClipSpec,
    references: tuple[ReferenceInjection, ...],
) -> None:
    """Ensure every active ClipSpec speaker matches a locked DB voice binding."""

    validate_locked_identity_graph(
        session, project_id=project_id, workflow_profile_id=workflow_profile_id
    )

    locked_bindings = session.scalars(
        select(ReferenceBinding).where(
            ReferenceBinding.workflow_profile_id == workflow_profile_id,
            ReferenceBinding.is_active.is_(True),
            ReferenceBinding.is_locked.is_(True),
        )
    ).all()
    by_speaker = {item.speaker_key: item for item in locked_bindings if item.speaker_key}
    audio_slots = {item.slot_index for item in references if item.slot_kind.value == "AUDIO"}
    active_speakers = tuple(dict.fromkeys(turn.speaker_key for turn in spec.dialogue_turns))
    for speaker_key in active_speakers:
        binding = by_speaker.get(speaker_key)
        if binding is None or binding.slot_index is None:
            raise ReferenceResolutionError(
                f"active speaker has no locked reference binding: {speaker_key}"
            )
        if binding.slot_index not in audio_slots:
            raise ReferenceResolutionError(
                f"active speaker audio reference is missing: {speaker_key}"
            )
        proposed = next((item for item in spec.bindings if item.speaker_key == speaker_key), None)
        if proposed is None or proposed.character_label != binding.entity_label:
            raise ReferenceResolutionError(
                f"LLM speaker identity differs from locked reference: {speaker_key}"
            )


def validate_locked_identity_graph(
    session: Session, *, project_id: uuid.UUID, workflow_profile_id: uuid.UUID
) -> None:
    """Reject contradictory Subject → Entity → Speaker → media bindings.

    Legacy rows containing only a speaker key remain readable, but any
    production binding that declares identity fields must form one consistent
    graph and provide both a picture and an audio reference for that identity.
    """
    rows = session.scalars(
        select(ReferenceBinding)
        .join(Reference, Reference.id == ReferenceBinding.reference_id)
        .where(
            Reference.project_id == project_id,
            ReferenceBinding.workflow_profile_id == workflow_profile_id,
            ReferenceBinding.is_active.is_(True),
            ReferenceBinding.is_locked.is_(True),
        )
    ).all()
    if not any(row.subject_key or row.entity_label for row in rows):
        return

    def consistent(key: str, field: str) -> None:
        seen: dict[str, str | None] = {}
        for row in rows:
            value = getattr(row, key)
            if not value:
                continue
            other = getattr(row, field)
            previous = seen.setdefault(value, other)
            if previous != other:
                raise ReferenceResolutionError(
                    f"identity graph conflict: {key}={value} maps to multiple {field} values"
                )

    consistent("subject_key", "speaker_key")
    consistent("speaker_key", "subject_key")
    consistent("speaker_key", "entity_label")

    by_identity: dict[tuple[str | None, str | None, str | None], set[str]] = {}
    for row in rows:
        if not (row.subject_key or row.entity_label or row.speaker_key):
            continue
        identity = (row.subject_key, row.entity_label, row.speaker_key)
        media = session.get(Reference, row.reference_id)
        if media is not None:
            by_identity.setdefault(identity, set()).add(media.media_type.value)
    for identity, media_types in by_identity.items():
        if identity[2] and not {"AUDIO", "VIDEO_AUDIO"}.intersection(media_types):
            raise ReferenceResolutionError(
                f"identity graph has no audio reference for speaker: {identity[2]}"
            )
        if identity[0] and "IMAGE" not in media_types:
            raise ReferenceResolutionError(
                f"identity graph has no picture reference for subject: {identity[0]}"
            )


def resolve_locked_references(
    session: Session,
    *,
    project_id: uuid.UUID,
    workflow_profile_id: uuid.UUID,
    reference_ids: tuple[uuid.UUID, ...],
) -> tuple[ReferenceInjection, ...]:
    """Resolve immutable project references to safe ComfyUI injections.

    Callers provide identities only. Slot indexes and paths come exclusively
    from locked ReferenceBinding rows; no LLM or UI supplied slot is trusted.
    """

    if len(reference_ids) != len(set(reference_ids)):
        raise ReferenceResolutionError("reference ids must be unique")
    profile = session.get(WorkflowProfile, workflow_profile_id)
    if profile is None or profile.project_id != project_id:
        raise ReferenceResolutionError("workflow profile does not belong to project")

    result: list[ReferenceInjection] = []
    for reference_id in reference_ids:
        reference = session.get(Reference, reference_id)
        if reference is None or reference.project_id != project_id:
            raise ReferenceResolutionError("reference does not belong to project")
        if not reference.is_active or not reference.is_locked:
            raise ReferenceResolutionError("reference must be active and locked")

        binding = session.scalar(
            select(ReferenceBinding)
            .where(
                ReferenceBinding.reference_id == reference.id,
                ReferenceBinding.workflow_profile_id == profile.id,
                ReferenceBinding.is_active.is_(True),
                ReferenceBinding.is_locked.is_(True),
            )
            .order_by(ReferenceBinding.slot_index)
        )
        if binding is None or binding.slot_kind is None or binding.slot_index is None:
            raise ReferenceResolutionError("reference has no locked workflow slot")
        input_path = reference.managed_path or reference.source_uri
        safe_path = _safe_input_path(input_path)
        result.append(
            ReferenceInjection(
                slot_kind=binding.slot_kind,
                slot_index=binding.slot_index,
                input_path=safe_path,
                # Required so this injection can be staged
                # (production/reference_staging.py) the same way a
                # ReferencePreset-resolved injection already is -- without
                # these, stage_reference_injections rejects the injection
                # outright ("no authority id").
                reference_id=str(reference.id),
                reference_version=reference.version,
                checksum=reference.checksum,
                # A locked AUDIO binding scoped to a speaker_key IS that
                # speaker's voice reference in this identity system (it has
                # no separate "primary vs. alternate voice" concept the way
                # ReferencePresetMember does) -- without this, voice
                # authority (build_voice_authority_evidence) can never
                # resolve a bound speaker's reference for this branch.
                speaker_key=binding.speaker_key,
                subject_key=binding.subject_key,
                is_primary_voice=(
                    binding.slot_kind is ReferenceSlotKind.AUDIO and binding.speaker_key is not None
                ),
            )
        )

    return tuple(result)


def _safe_input_path(value: str | None) -> str:
    if not value:
        raise ReferenceResolutionError("reference has no managed input path")
    if "\\" in value:
        raise ReferenceResolutionError("reference input path contains unsafe separator")
    path = PurePosixPath(value.strip())
    if path.is_absolute() or ".." in path.parts or path.name in {"", ".", ".."}:
        raise ReferenceResolutionError("reference input path must be relative and safe")
    return path.as_posix()
