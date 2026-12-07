from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Episode, StoryEvent, StoryProjection
from h3_studio.domain.enums import StoryEventType
from h3_studio.story.schemas import (
    EpisodeBible,
    PacingReport,
    StoryClockSnapshot,
    StoryEventPayload,
    StoryMemory,
    StoryProjectionSnapshot,
)


class StoryEventError(ValueError):
    """Raised when an event cannot be appended or replayed safely."""


@dataclass(frozen=True)
class EventChainVerification:
    valid: bool
    event_count: int
    errors: tuple[str, ...]


def append_story_event(
    session: Session,
    episode_id: uuid.UUID,
    event: StoryEventPayload,
) -> StoryEvent:
    """Append an immutable, hash-chained event within the caller transaction."""
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise StoryEventError("episode does not exist")
    if event.idempotency_key:
        existing = session.scalar(
            select(StoryEvent).where(
                StoryEvent.episode_id == episode_id,
                StoryEvent.idempotency_key == event.idempotency_key,
            )
        )
        if existing is not None:
            return existing

    last = session.scalar(
        select(StoryEvent)
        .where(StoryEvent.episode_id == episode_id)
        .order_by(StoryEvent.sequence_number.desc())
        .limit(1)
    )
    sequence = (last.sequence_number if last else 0) + 1
    previous_hash = last.event_hash if last else None
    canonical = {
        "episode_id": str(episode_id),
        "sequence_number": sequence,
        "event_type": event.event_type.value,
        "aggregate_type": event.aggregate_type,
        "aggregate_id": event.aggregate_id,
        "actor_type": event.actor_type.value,
        "actor_id": event.actor_id,
        "payload": event.payload,
        "correlation_id": event.correlation_id,
        "idempotency_key": event.idempotency_key,
        "schema_version": event.schema_version,
        "previous_hash": previous_hash,
    }
    event_hash = hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    record = StoryEvent(
        episode_id=episode_id,
        sequence_number=sequence,
        event_type=event.event_type,
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        payload_json=event.payload,
        correlation_id=event.correlation_id,
        idempotency_key=event.idempotency_key,
        schema_version=event.schema_version,
        previous_hash=previous_hash,
        event_hash=event_hash,
    )
    session.add(record)
    session.flush()
    apply_event_to_episode_projection(session, episode, record)
    session.flush()
    return record


def verify_event_chain(session: Session, episode_id: uuid.UUID) -> EventChainVerification:
    events = list(
        session.scalars(
            select(StoryEvent)
            .where(StoryEvent.episode_id == episode_id)
            .order_by(StoryEvent.sequence_number)
        )
    )
    errors: list[str] = []
    previous_hash: str | None = None
    for expected, event in enumerate(events, start=1):
        if event.sequence_number != expected:
            errors.append(f"expected sequence {expected}, found {event.sequence_number}")
        if event.previous_hash != previous_hash:
            errors.append(f"event {event.sequence_number} previous hash mismatch")
        canonical = {
            "episode_id": str(episode_id),
            "sequence_number": event.sequence_number,
            "event_type": event.event_type.value,
            "aggregate_type": event.aggregate_type,
            "aggregate_id": event.aggregate_id,
            "actor_type": event.actor_type.value,
            "actor_id": event.actor_id,
            "payload": event.payload_json,
            "correlation_id": event.correlation_id,
            "idempotency_key": event.idempotency_key,
            "schema_version": event.schema_version,
            "previous_hash": event.previous_hash,
        }
        expected_hash = hashlib.sha256(
            json.dumps(
                canonical,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        if event.event_hash != expected_hash:
            errors.append(f"event {event.sequence_number} hash mismatch")
        previous_hash = event.event_hash
    return EventChainVerification(not errors, len(events), tuple(errors))


def replay_story_projection(session: Session, episode_id: uuid.UUID) -> StoryProjectionSnapshot:
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise StoryEventError("episode does not exist")
    bible = None
    if episode.bible_json:
        try:
            bible = EpisodeBible.model_validate(episode.bible_json)
        except ValidationError:
            # Legacy episodes may contain a partial pre-M4 bible projection.
            # The strict Story API will require a complete EpisodeBible before update.
            bible = None
    memory = StoryMemory()
    clock = StoryClockSnapshot()
    pacing: PacingReport | None = None
    events = session.scalars(
        select(StoryEvent)
        .where(StoryEvent.episode_id == episode_id)
        .order_by(StoryEvent.sequence_number)
    )
    for event in events:
        bible, memory, clock, pacing = _apply_event(bible, memory, clock, pacing, event)
    return StoryProjectionSnapshot(
        episode_id=str(episode_id),
        last_event_sequence=(event.sequence_number if "event" in locals() else 0),
        bible=bible,
        memory=memory,
        clock=clock,
        pacing=pacing,
    )


def apply_event_to_episode_projection(
    session: Session,
    episode: Episode,
    event: StoryEvent,
) -> StoryProjection:
    projection = episode.story_projection
    if projection is None:
        projection = StoryProjection(
            episode=episode,
            bible_json=dict(episode.bible_json),
            memory_json=StoryMemory().model_dump(mode="json"),
            clock_json=StoryClockSnapshot().model_dump(mode="json"),
            pacing_json={},
        )
        session.add(projection)
    bible, memory, clock, pacing = _apply_event(
        _parse_optional_bible(projection.bible_json),
        StoryMemory.model_validate(projection.memory_json or {}),
        StoryClockSnapshot.model_validate(projection.clock_json or {}),
        PacingReport.model_validate(projection.pacing_json) if projection.pacing_json else None,
        event,
    )
    projection.last_event_sequence = event.sequence_number
    projection.bible_json = bible.model_dump(mode="json") if bible else {}
    projection.memory_json = memory.model_dump(mode="json")
    projection.clock_json = clock.model_dump(mode="json")
    projection.pacing_json = pacing.model_dump(mode="json") if pacing else {}
    projection.projection_hash = _projection_hash(projection)
    return projection


def _projection_hash(projection: StoryProjection) -> str:
    canonical = {
        "episode_id": str(projection.episode_id),
        "last_event_sequence": projection.last_event_sequence,
        "bible": projection.bible_json,
        "memory": projection.memory_json,
        "clock": projection.clock_json,
        "pacing": projection.pacing_json,
    }
    return hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def projection_hash(projection: StoryProjection) -> str:
    """Return the canonical digest used to verify stored projection integrity."""
    return _projection_hash(projection)


def _parse_optional_bible(value: dict[str, Any]) -> EpisodeBible | None:
    if not value:
        return None
    try:
        return EpisodeBible.model_validate(value)
    except ValidationError:
        return None


def _apply_event(
    bible: EpisodeBible | None,
    memory: StoryMemory,
    clock: StoryClockSnapshot,
    pacing: PacingReport | None,
    event: StoryEvent,
) -> tuple[EpisodeBible | None, StoryMemory, StoryClockSnapshot, PacingReport | None]:
    payload: dict[str, Any] = event.payload_json
    if event.event_type is StoryEventType.BIBLE_UPDATED:
        bible = EpisodeBible.model_validate(payload["bible"])
    elif event.event_type is StoryEventType.MEMORY_CONFIRMED:
        memory = StoryMemory.model_validate(payload["memory"])
    elif event.event_type is StoryEventType.CANONICAL_STATE_UPDATED:
        clock = StoryClockSnapshot.model_validate(payload["clock"])
    elif event.event_type is StoryEventType.PACING_EVALUATED:
        pacing = PacingReport.model_validate(payload["report"])
    elif event.event_type is StoryEventType.MEMORY_DELTA_CONFIRMED:
        # LF2-R4T-F14-B3-1: the payload is an already-stamped
        # CanonicalMemoryDeltaEventPayloadV1 (backend identity resolved at
        # approval time, before persistence -- see story/memory_updates.py).
        # apply_stamped_memory_delta is the SAME function used for live
        # application right after stamping, so incremental application and
        # full replay are structurally guaranteed to produce identical
        # StoryMemory for the same event sequence.
        from h3_studio.story.memory_updates import apply_stamped_memory_delta
        from h3_studio.story.schemas import CanonicalMemoryDeltaEventPayloadV1

        envelope = CanonicalMemoryDeltaEventPayloadV1.model_validate(payload)
        memory = apply_stamped_memory_delta(memory, envelope)
    return bible, memory, clock, pacing
