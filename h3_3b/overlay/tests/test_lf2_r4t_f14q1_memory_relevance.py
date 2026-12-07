"""F14-Q1 — scoped canonical durable-memory planner selection."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy.orm import Session

from h3_studio.db.models import Episode, Project
from h3_studio.domain.enums import StoryActorType, StoryEventType
from h3_studio.planning.context_adequacy import evaluate_context_adequacy
from h3_studio.planning.schemas import StoryPacket
from h3_studio.production.memory_delta_approval import (
    MemoryDeltaApprovalError,
    validate_and_stamp_confirmed_memory_deltas,
)
from h3_studio.story.events import append_story_event, replay_story_projection, verify_event_chain
from h3_studio.story.memory_updates import apply_stamped_memory_delta, stamp_canonical_memory_delta
from h3_studio.story.packet import build_planner_input_payload, stable_planner_json
from h3_studio.story.schemas import (
    ConfirmedCallbackDelta,
    ConfirmedKnowledgeDelta,
    ConfirmedThreadDelta,
    ConfirmedWorldFactDelta,
    StoryEventPayload,
    StoryMemory,
)


def _packet(*, story_memory: dict[str, object]) -> StoryPacket:
    return StoryPacket.model_validate(
        {
            "episode_title": "Q1",
            "clip_index": 2,
            "act_title": "Act",
            "scene_title": "Scene",
            "beat_title": "Beat",
            "goal": "Move the current relationship forward.",
            "conflict": "The present characters hesitate.",
            "required_change": "The present characters make a small choice.",
            "current_act": {"id": "act-1", "sequence_number": 1},
            "current_scene": {"id": "scene-1", "participants": ["luca"]},
            "current_beat": {"id": "beat-1", "sequence_number": 1},
            "valid_speakers": ("luca",),
            "speech_production_envelope": {"effective_new_footage_sec": 4.25},
            "story_memory": story_memory,
            "creative_director_context": {
                "characters": {
                    "luca": {"core_desire": "belong"},
                    "alberto": {"core_desire": "protect"},
                    "marco": {"core_desire": "escape"},
                },
                "relationships": [
                    {"character_a": "luca", "character_b": "alberto", "current_tension": "fragile"}
                ],
            },
        }
    )


def _memory() -> dict[str, object]:
    return {
        "established_facts": [
            {"stable_id": "fact-l", "fact_summary": "Luca owns the map.", "related_entity_keys": ["luca"]},
            {"stable_id": "fact-m", "fact_summary": "Marco owes a harbor fee.", "related_entity_keys": ["marco"]},
            {"stable_id": "fact-legacy", "fact_summary": "The harbor closes at dusk."},
        ],
        "callbacks": [
            {"stable_id": "callback-l", "setup_summary": "Luca hid the compass.", "related_entity_keys": ["luca"]},
            {"stable_id": "callback-m", "setup_summary": "Marco lost the receipt.", "related_entity_keys": ["marco"]},
            {"stable_id": "callback-legacy", "setup_summary": "A bell rang at noon."},
        ],
        "unresolved_threads": [
            {
                "thread_id": "thread-l",
                "summary": "Luca must decide whether to share the map.",
                "status": "OPEN",
                "introduced_clip_index": 1,
                "priority": "HIGH",
                "current_state": "Luca is avoiding the decision.",
                "related_entity_keys": ["luca"],
            },
            {
                "thread_id": "thread-m",
                "summary": "Marco must pay the fee.",
                "status": "OPEN",
                "introduced_clip_index": 1,
                "priority": "MEDIUM",
                "current_state": "Marco is looking for coins.",
                "related_entity_keys": ["marco"],
            },
            {
                "thread_id": "thread-legacy",
                "summary": "The old radio may still work.",
                "status": "OPEN",
                "introduced_clip_index": 1,
                "priority": "LOW",
                "current_state": "Nobody has checked it.",
            },
        ],
        "promises_and_commitments": [
            {"stable_id": "promise-l", "speaker": "luca", "target": "alberto", "content": "Show the map."},
            {"stable_id": "promise-m", "speaker": "marco", "target": "alberto", "content": "Pay tomorrow."},
        ],
        "character_knowledge": {
            "luca": [{"epistemic_status": "BELIEVES", "fact_summary": "Marco may leave."}],
        },
        "relationship_state": {
            "alberto:luca": {"entity_a": "alberto", "entity_b": "luca", "current_tension": "fragile"},
        },
    }


def test_scoped_durable_memory_selects_relevant_and_preserves_legacy_items() -> None:
    packet = _packet(story_memory=_memory())
    payload = build_planner_input_payload(packet)
    durable = payload["canonical_reality"]["durable_memory"]

    assert [item["fact_summary"] for item in durable["world_facts"]] == [
        "Luca owns the map.",
        "The harbor closes at dusk.",
    ]
    assert [item["setup_summary"] for item in durable["open_callbacks"]] == [
        "Luca hid the compass.",
        "A bell rang at noon.",
    ]
    assert [item["summary"] for item in durable["unresolved_threads"]] == [
        "Luca must decide whether to share the map.",
        "The old radio may still work.",
    ]
    assert [item["content"] for item in durable["open_promises"]] == ["Show the map."]
    serialized = stable_planner_json(payload)
    assert "related_entity_keys" not in serialized
    assert "Marco owes a harbor fee." not in serialized
    assert "Marco lost the receipt." not in serialized


def test_context_adequacy_records_scope_counts_outside_llm_payload() -> None:
    packet = _packet(story_memory=_memory())
    payload = build_planner_input_payload(packet)
    contract = evaluate_context_adequacy(packet, payload)
    reports = {item.category: item for item in contract.categories}

    world = reports["relevant_world_facts"]
    assert (world.candidate_item_count, world.selected_relevant_count) == (3, 2)
    assert (world.unscoped_backward_compatible_count, world.excluded_by_scope_count) == (1, 1)
    assert world.token_contribution > 0
    callback = reports["open_callbacks"]
    thread = reports["open_unresolved_threads"]
    assert callback.excluded_by_scope_count == 1
    assert thread.excluded_by_scope_count == 1
    assert world.missing_mandatory_scope_count == 0


@dataclass
class _Candidate:
    id: str
    clip_spec_json: dict[str, object]


def _candidate() -> _Candidate:
    return _Candidate(
        id="candidate-q1",
        clip_spec_json={
            "bindings": [
                {
                    "speaker_key": "luca-speaker",
                    "subject_index": 1,
                    "character_label": "Luca",
                    "entity_key": "luca",
                    "picture_slot_indexes": [1],
                    "audio_slot_index": 1,
                }
            ]
        },
    )


def test_reviewer_scope_resolves_to_canonical_entity_and_unknown_fails_closed() -> None:
    known = ConfirmedWorldFactDelta(
        operation="CREATE",
        fact_summary="Luca owns the map.",
        related_entity_keys=("Luca",),
        evidence_source="ACTUAL_ENDING",
        evidence_detail="The approved ending shows Luca carrying the map.",
    )
    envelopes, memory = validate_and_stamp_confirmed_memory_deltas(
        (known,),
        episode_id="episode-q1",
        candidate=_candidate(),  # type: ignore[arg-type]
        clip_id="clip-q1",
        clip_index=1,
        current_memory=StoryMemory(),
    )
    assert envelopes[0].delta.related_entity_keys == ("luca",)
    assert memory.established_facts[0]["related_entity_keys"] == ["luca"]

    unknown = known.model_copy(update={"related_entity_keys": ("unknown-entity",)})
    with pytest.raises(MemoryDeltaApprovalError, match="unresolvable entity"):
        validate_and_stamp_confirmed_memory_deltas(
            (unknown,),
            episode_id="episode-q1",
            candidate=_candidate(),  # type: ignore[arg-type]
            clip_id="clip-q1",
            clip_index=1,
            current_memory=StoryMemory(),
        )


def _episode(session: Session) -> Episode:
    project = Project(name="Q1", slug=f"q1-{uuid.uuid4().hex}")
    episode = Episode(project=project, episode_number=1, title="Q1")
    session.add(project)
    session.flush()
    return episode


def test_scoped_memory_event_replay_matches_persisted_projection(session: Session) -> None:
    episode = _episode(session)
    memory = StoryMemory()
    deltas = (
        ConfirmedWorldFactDelta(
            operation="CREATE", fact_summary="Luca owns the map.", related_entity_keys=("luca",),
            evidence_source="ACTUAL_ENDING", evidence_detail="visible map",
        ),
        ConfirmedCallbackDelta(
            operation="CREATE", setup_summary="Alberto notices the map.", related_entity_keys=("alberto",),
            evidence_source="APPROVED_ACTION", evidence_detail="approved action",
        ),
        ConfirmedThreadDelta(
            operation="CREATE", summary="Luca must share the map.", related_entity_keys=("luca",),
            evidence_source="ACTUAL_ENDING", evidence_detail="ending state",
        ),
    )
    for ordinal, delta in enumerate(deltas):
        envelope = stamp_canonical_memory_delta(
            delta,
            episode_id=str(episode.id),
            candidate_id="candidate-q1",
            clip_id="clip-q1",
            clip_index=1,
            ordinal=ordinal,
            current_memory=memory,
        )
        memory = apply_stamped_memory_delta(memory, envelope)
        append_story_event(
            session,
            episode.id,
            StoryEventPayload(
                event_type=StoryEventType.MEMORY_DELTA_CONFIRMED,
                aggregate_type="CANDIDATE",
                aggregate_id="candidate-q1",
                actor_type=StoryActorType.HUMAN,
                idempotency_key=f"q1-memory-{ordinal}",
                payload=envelope.model_dump(mode="json"),
            ),
        )
    session.flush()

    replayed = replay_story_projection(session, episode.id)
    assert verify_event_chain(session, episode.id).valid is True
    assert replayed.memory == memory
    assert episode.story_projection is not None
    assert StoryMemory.model_validate(episode.story_projection.memory_json) == replayed.memory


def test_knowledge_and_relationship_authority_remain_separate_from_world_truth() -> None:
    memory = StoryMemory()
    knowledge = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="MISTAKEN",
        fact_summary="Alberto has left town.", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="reviewer confirms Luca believes it.",
    )
    envelope = stamp_canonical_memory_delta(
        knowledge, episode_id="ep", candidate_id="cand", clip_id="clip", clip_index=1,
        ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, envelope)
    packet = _packet(story_memory=memory.model_dump(mode="json"))
    payload = build_planner_input_payload(packet)
    assert payload["canonical_reality"]["durable_memory"]["world_facts"] == []
    characters = payload["creative_authority"]["characters_relationships_world"]["characters"]
    assert characters["luca"]["canonical_current_state"]["knowledge"][0]["epistemic_status"] == "MISTAKEN"
