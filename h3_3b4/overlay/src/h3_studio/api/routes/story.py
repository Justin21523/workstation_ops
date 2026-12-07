from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.models import (
    Episode,
    StoryEvent,
    StoryMemoryRevision,
    StoryProjection,
)
from h3_studio.domain.enums import PlanningRevisionStatus, StoryActorType, StoryEventType
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.planning.service import PlanningService, PlanningServiceError
from h3_studio.planning.system_prompts import MEMORY_SYSTEM_PROMPT
from h3_studio.story.events import (
    append_story_event,
    projection_hash,
    replay_story_projection,
    verify_event_chain,
)
from h3_studio.story.pacing import evaluate_episode_pacing
from h3_studio.story.schemas import (
    EpisodeBible,
    PacingReport,
    StoryEventPayload,
    StoryMemory,
    StoryProjectionSnapshot,
)

router = APIRouter(prefix="/story", tags=["story"])


class BibleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    bible: EpisodeBible
    expected_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=1, max_length=240)


class BibleResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_id: uuid.UUID
    version: int
    bible: EpisodeBible


class StoryEventResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    episode_id: uuid.UUID
    sequence_number: int
    event_type: StoryEventType
    aggregate_type: str
    aggregate_id: str
    actor_type: StoryActorType
    actor_id: str | None
    payload: dict[str, Any]
    correlation_id: str | None
    idempotency_key: str | None
    previous_hash: str | None
    event_hash: str


class ProjectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    snapshot: StoryProjectionSnapshot
    projection_hash: str | None


class VerificationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    valid_event_chain: bool
    projection_matches_replay: bool
    event_count: int
    errors: tuple[str, ...]


class MemoryProposalRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    creative_direction: str = Field(default="", max_length=4000)
    custom_memory: dict[str, Any] | None = None


class MemoryRevisionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    episode_id: uuid.UUID
    revision_number: int
    status: str
    memory: StoryMemory
    source_model: str | None
    rejection_reason: str | None
    confirmed_at: Any | None


def _factory(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.session_factory)


def _event_response(event: StoryEvent) -> StoryEventResponse:
    return StoryEventResponse(
        id=event.id,
        episode_id=event.episode_id,
        sequence_number=event.sequence_number,
        event_type=event.event_type,
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        payload=dict(event.payload_json),
        correlation_id=event.correlation_id,
        idempotency_key=event.idempotency_key,
        previous_hash=event.previous_hash,
        event_hash=event.event_hash,
    )


def _memory_revision_response(revision: StoryMemoryRevision) -> MemoryRevisionResponse:
    return MemoryRevisionResponse(
        id=revision.id,
        episode_id=revision.episode_id,
        revision_number=revision.revision_number,
        status=revision.status.value,
        memory=StoryMemory.model_validate(revision.payload_json),
        source_model=revision.source_model,
        rejection_reason=revision.rejection_reason,
        confirmed_at=revision.confirmed_at,
    )


@router.get("/episodes/{episode_id}/bible", response_model=BibleResponse)
def get_bible(episode_id: uuid.UUID, request: Request) -> BibleResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        if not episode.bible_json:
            raise HTTPException(status_code=409, detail="episode bible is not initialized")
        projection = episode.story_projection
        return BibleResponse(
            episode_id=episode.id,
            version=projection.last_event_sequence if projection else 0,
            bible=EpisodeBible.model_validate(episode.bible_json),
        )


@router.put("/episodes/{episode_id}/bible", response_model=BibleResponse)
def update_bible(
    episode_id: uuid.UUID,
    payload: BibleUpdateRequest,
    request: Request,
) -> BibleResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        projection = episode.story_projection
        current_version = projection.last_event_sequence if projection else 0
        if current_version != payload.expected_version:
            raise HTTPException(status_code=409, detail="story version conflict")
        bible_json = payload.bible.model_dump(mode="json")
        episode.bible_json = bible_json
        append_story_event(
            session,
            episode_id,
            StoryEventPayload(
                event_type=StoryEventType.BIBLE_UPDATED,
                aggregate_type="EPISODE",
                aggregate_id=str(episode_id),
                actor_type=StoryActorType.HUMAN,
                idempotency_key=payload.idempotency_key,
                payload={"bible": bible_json},
            ),
        )
        session.commit()
        projection = episode.story_projection
        return BibleResponse(
            episode_id=episode.id,
            version=projection.last_event_sequence if projection else 0,
            bible=payload.bible,
        )


@router.get("/episodes/{episode_id}/events", response_model=list[StoryEventResponse])
def list_events(episode_id: uuid.UUID, request: Request) -> list[StoryEventResponse]:
    with _factory(request)() as session:
        if session.get(Episode, episode_id) is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        events = session.scalars(
            select(StoryEvent)
            .where(StoryEvent.episode_id == episode_id)
            .order_by(StoryEvent.sequence_number)
        )
        return [_event_response(event) for event in events]


@router.get("/episodes/{episode_id}/memory", response_model=StoryMemory)
def get_memory(episode_id: uuid.UUID, request: Request) -> StoryMemory:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        projection = episode.story_projection
        return StoryMemory.model_validate(projection.memory_json if projection else {})


@router.post(
    "/episodes/{episode_id}/memory/propose",
    response_model=MemoryRevisionResponse,
    status_code=202,
)
async def propose_memory(
    episode_id: uuid.UUID,
    payload: MemoryProposalRequest,
    request: Request,
) -> MemoryRevisionResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        current_memory = StoryMemory.model_validate(
            episode.story_projection.memory_json if episode.story_projection else {}
        )
        context: dict[str, object] = {
            "episode_id": str(episode.id),
            "bible": dict(episode.bible_json),
            "canonical_story_state": dict(episode.canonical_story_state_json),
            "approved_ledger": [
                {
                    "clip_index": item.clip_index,
                    "actual_ending_state": dict(item.actual_ending_state_json),
                    "context": dict(item.context_json),
                }
                for item in episode.story_ledger
            ],
            "current_memory": current_memory.model_dump(mode="json"),
            "creative_direction": payload.creative_direction,
        }
    settings = request.app.state.settings

    if payload.custom_memory is not None:
        memory = StoryMemory.model_validate(payload.custom_memory)
        source_model = "HUMAN_CORRECTION"
    else:
        try:
            async with LlamaCppProvider(
                settings.llm_base_url,
                settings.llm_model_id,
                timeout_sec=settings.llm_timeout_sec,
                max_retries=settings.llm_max_retries,
            ) as provider:
                memory_payload = await PlanningService(provider).propose_structured(
                    StoryMemory,
                    context,
                    instruction=MEMORY_SYSTEM_PROMPT,
                )
        except PlanningServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        memory = StoryMemory.model_validate(memory_payload)
        source_model = settings.llm_model_id

    # 解決 unhashable type dict TypeError Bug
    def _hashable_fact(fact: dict[str, Any]) -> tuple[tuple[str, str], ...]:
        return tuple(sorted((k, str(v)) for k, v in fact.items()))

    curr_facts = {_hashable_fact(f) for f in current_memory.established_facts}
    proposed_facts = {_hashable_fact(f) for f in memory.established_facts}

    if not curr_facts.issubset(proposed_facts):
        raise HTTPException(
            status_code=422,
            detail="memory proposal cannot remove established facts",
        )

    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        assert episode is not None
        revision = StoryMemoryRevision(
            episode=episode,
            revision_number=(
                max(
                    (item.revision_number for item in episode.memory_revisions),
                    default=0,
                )
                + 1
            ),
            payload_json=memory.model_dump(mode="json"),
            source_model=source_model,
        )
        session.add(revision)
        session.commit()
        return _memory_revision_response(revision)


@router.get("/episodes/{episode_id}/memory/revisions", response_model=list[MemoryRevisionResponse])
def list_memory_revisions(episode_id: uuid.UUID, request: Request) -> list[MemoryRevisionResponse]:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        return [_memory_revision_response(item) for item in episode.memory_revisions]


@router.post("/memory-revisions/{revision_id}/confirm", response_model=MemoryRevisionResponse)
def confirm_memory_revision(revision_id: uuid.UUID, request: Request) -> MemoryRevisionResponse:
    with _factory(request)() as session:
        revision = session.get(StoryMemoryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="memory revision does not exist")
        if revision.status.value == "REJECTED":
            raise HTTPException(status_code=409, detail="memory revision is already rejected")
        if revision.status.value == "CONFIRMED":
            return _memory_revision_response(revision)
        memory = StoryMemory.model_validate(revision.payload_json)
        append_story_event(
            session,
            revision.episode_id,
            StoryEventPayload(
                event_type=StoryEventType.MEMORY_CONFIRMED,
                aggregate_type="MEMORY_REVISION",
                aggregate_id=str(revision.id),
                actor_type=StoryActorType.HUMAN,
                payload={"memory": memory.model_dump(mode="json")},
                idempotency_key=f"memory-confirm:{revision.id}",
            ),
        )
        revision.status = PlanningRevisionStatus.CONFIRMED
        revision.confirmed_at = datetime.now(UTC)
        session.commit()
        return _memory_revision_response(revision)


@router.post("/memory-revisions/{revision_id}/reject", response_model=MemoryRevisionResponse)
def reject_memory_revision(revision_id: uuid.UUID, request: Request) -> MemoryRevisionResponse:
    with _factory(request)() as session:
        revision = session.get(StoryMemoryRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="memory revision does not exist")
        if revision.status.value == "CONFIRMED":
            raise HTTPException(status_code=409, detail="memory revision is already confirmed")
        revision.status = PlanningRevisionStatus.REJECTED
        revision.rejection_reason = "Rejected by human reviewer."
        session.commit()
        return _memory_revision_response(revision)


@router.get("/episodes/{episode_id}/projection", response_model=ProjectionResponse)
def get_projection(episode_id: uuid.UUID, request: Request) -> ProjectionResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        snapshot = replay_story_projection(session, episode_id)
        projection = episode.story_projection
        return ProjectionResponse(
            snapshot=snapshot,
            projection_hash=projection.projection_hash if projection else None,
        )


@router.get("/episodes/{episode_id}/projection/verify", response_model=VerificationResponse)
def verify_projection(episode_id: uuid.UUID, request: Request) -> VerificationResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        chain = verify_event_chain(session, episode_id)
        replay = replay_story_projection(session, episode_id)
        projection = episode.story_projection
        matches = bool(projection)
        if projection:
            matches = projection.last_event_sequence == replay.last_event_sequence
        if projection:
            replay_bible = replay.bible.model_dump(mode="json") if replay.bible else {}
            matches = matches and projection.bible_json == replay_bible
            matches = matches and projection.memory_json == replay.memory.model_dump(mode="json")
            matches = matches and projection.clock_json == replay.clock.model_dump(mode="json")
            matches = matches and projection.projection_hash == projection_hash(projection)
        errors = list(chain.errors)
        if not matches:
            errors.append("stored story projection does not match event replay")
        return VerificationResponse(
            valid_event_chain=chain.valid,
            projection_matches_replay=matches,
            event_count=chain.event_count,
            errors=tuple(errors),
        )


@router.post("/episodes/{episode_id}/projection/rebuild", response_model=ProjectionResponse)
def rebuild_projection(episode_id: uuid.UUID, request: Request) -> ProjectionResponse:
    with _factory(request)() as session:
        episode = session.get(Episode, episode_id)
        if episode is None:
            raise HTTPException(status_code=404, detail="episode does not exist")
        snapshot = replay_story_projection(session, episode_id)
        projection = episode.story_projection
        if projection is None:
            projection = StoryProjection(episode=episode)
            session.add(projection)
        projection.last_event_sequence = snapshot.last_event_sequence
        projection.bible_json = snapshot.bible.model_dump(mode="json") if snapshot.bible else {}
        projection.memory_json = snapshot.memory.model_dump(mode="json")
        projection.clock_json = snapshot.clock.model_dump(mode="json")
        projection.pacing_json = snapshot.pacing.model_dump(mode="json") if snapshot.pacing else {}
        projection.projection_hash = projection_hash(projection)
        session.commit()
        return ProjectionResponse(snapshot=snapshot, projection_hash=projection.projection_hash)


@router.get("/episodes/{episode_id}/pacing", response_model=PacingReport)
def get_pacing(episode_id: uuid.UUID, request: Request) -> PacingReport:
    with _factory(request)() as session:
        try:
            return evaluate_episode_pacing(session, episode_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
