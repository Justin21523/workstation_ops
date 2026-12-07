"""LF2-R4T-F14-B3-1 -- strict confirmation/canonical-memory models, pure
StoryMemory merge functions, and event replay support. No production
approval/API wiring is exercised here (that is B3-2 scope); everything in
this file is a pure, DB-free unit test."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.domain.enums import StoryActorType, StoryEventType
from h3_studio.story.events import _apply_event
from h3_studio.story.memory_updates import (
    MemoryDeltaError,
    apply_stamped_memory_delta,
    generate_stable_memory_id,
    relationship_pair_key,
    stamp_canonical_memory_delta,
)
from h3_studio.story.schemas import (
    CanonicalMemoryDeltaEventPayloadV1,
    ConfirmedCallbackDelta,
    ConfirmedKnowledgeDelta,
    ConfirmedPromiseDelta,
    ConfirmedRelationshipDelta,
    ConfirmedThreadDelta,
    ConfirmedWorldFactDelta,
    StoryClockSnapshot,
    StoryMemory,
)


def _fake_event(event_type: StoryEventType, payload: dict) -> object:
    class _FakeEvent:
        pass

    event = _FakeEvent()
    event.event_type = event_type  # type: ignore[attr-defined]
    event.payload_json = payload  # type: ignore[attr-defined]
    return event


# 1. Strict discriminated-union parsing.
def test_discriminated_union_parses_each_kind_by_kind_field() -> None:
    knowledge = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="x", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    envelope = CanonicalMemoryDeltaEventPayloadV1(
        episode_id="ep", candidate_id="cand", clip_id="clip", clip_index=1,
        stable_id="abc", delta=knowledge,
    )
    reparsed = CanonicalMemoryDeltaEventPayloadV1.model_validate(envelope.model_dump(mode="json"))
    assert isinstance(reparsed.delta, ConfirmedKnowledgeDelta)
    assert reparsed.delta.kind == "KNOWLEDGE_DELTA"


# 2. Arbitrary/extra fields rejected.
def test_extra_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        ConfirmedKnowledgeDelta.model_validate({
            "operation": "CREATE", "entity_key": "luca", "epistemic_status": "WAS_TOLD",
            "fact_summary": "x", "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "y",
            "unexpected_field": "should not be allowed",
        })


# 3. Knowledge cannot write world facts (structural, not conventional).
def test_knowledge_delta_never_touches_established_facts() -> None:
    memory = StoryMemory()
    knowledge = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="Marco can allegedly see ghosts", evidence_source="DIALOGUE_TURN",
        evidence_detail="Clip 7 dialogue", evidence_dialogue_turn_order=0,
    )
    envelope = stamp_canonical_memory_delta(
        knowledge, episode_id="ep", candidate_id="cand-1", clip_id="clip-1",
        clip_index=7, ordinal=0, current_memory=memory,
    )
    new_memory = apply_stamped_memory_delta(memory, envelope)
    assert new_memory.established_facts == ()
    assert "luca" in new_memory.character_knowledge


# 4. World-fact invalid evidence source rejected.
def test_world_fact_rejects_dialogue_turn_and_generic_reviewer_confirmation_evidence() -> None:
    with pytest.raises(ValidationError):
        ConfirmedWorldFactDelta.model_validate({
            "operation": "CREATE", "fact_summary": "Marco can see ghosts",
            "evidence_source": "DIALOGUE_TURN", "evidence_detail": "someone said so",
        })
    with pytest.raises(ValidationError):
        ConfirmedWorldFactDelta.model_validate({
            "operation": "CREATE", "fact_summary": "Marco can see ghosts",
            "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "someone said so",
        })
    # Only the closed, stronger-authority set is accepted.
    ConfirmedWorldFactDelta(
        operation="CREATE", fact_summary="Marco can see ghosts",
        evidence_source="WORLD_AUTHORITY_OVERRIDE", evidence_detail="reviewer world-authority call",
    )


# 5. Stable Entity identity validation helper.
@pytest.mark.parametrize("bad_key", ["s1", "S2", "subject_3", "(s4)", "  s5  "])
def test_local_subject_labels_rejected_as_entity_identity(bad_key: str) -> None:
    with pytest.raises(ValidationError):
        ConfirmedKnowledgeDelta(
            operation="CREATE", entity_key=bad_key, epistemic_status="WAS_TOLD",
            fact_summary="x", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
        )


def test_real_entity_keys_accepted() -> None:
    ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="x", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )


# 6. Canonical relationship pair serialization is order-independent.
def test_relationship_pair_key_is_order_independent() -> None:
    assert relationship_pair_key("luca", "alberto") == relationship_pair_key("alberto", "luca")
    assert relationship_pair_key("luca", "alberto") == "alberto:luca"


# 7. Backend-generated stable-ID behavior (CREATE never accepts a client id).
def test_create_rejects_client_supplied_target_stable_id() -> None:
    with pytest.raises(ValidationError):
        ConfirmedKnowledgeDelta(
            operation="CREATE", target_stable_id="client-chosen-id", entity_key="luca",
            epistemic_status="WAS_TOLD", fact_summary="x",
            evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
        )


def test_create_generates_deterministic_id_never_from_free_text() -> None:
    memory = StoryMemory()
    delta_a = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="text A", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    delta_b = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="completely different text B", evidence_source="REVIEWER_CONFIRMATION",
        evidence_detail="y",
    )
    env_a = stamp_canonical_memory_delta(
        delta_a, episode_id="ep", candidate_id="cand-1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    env_b = stamp_canonical_memory_delta(
        delta_b, episode_id="ep", candidate_id="cand-1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    # Same episode/candidate/kind/entity/ordinal -> same id, REGARDLESS of
    # the free-text fact_summary -- identity is never content-derived.
    assert env_a.stable_id == env_b.stable_id
    assert env_a.stable_id == generate_stable_memory_id(
        episode_id="ep", candidate_id="cand-1", kind="KNOWLEDGE_DELTA",
        canonical_subject="luca", ordinal=0,
    )


# 8. Update/resolve requires existing stable ID.
def test_update_requires_target_that_exists_in_current_memory() -> None:
    memory = StoryMemory()
    update = ConfirmedKnowledgeDelta(
        operation="UPDATE", target_stable_id="does-not-exist", entity_key="luca",
        epistemic_status="KNOWS_TRUE", fact_summary="x",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    with pytest.raises(MemoryDeltaError):
        stamp_canonical_memory_delta(
            update, episode_id="ep", candidate_id="cand-2", clip_id="clip-2",
            clip_index=2, ordinal=0, current_memory=memory,
        )


def test_update_succeeds_when_target_exists() -> None:
    memory = StoryMemory()
    create = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="original", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env1 = stamp_canonical_memory_delta(
        create, episode_id="ep", candidate_id="cand-1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    update = ConfirmedKnowledgeDelta(
        operation="UPDATE", target_stable_id=env1.stable_id, entity_key="luca",
        epistemic_status="KNOWS_TRUE", fact_summary="corrected",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env2 = stamp_canonical_memory_delta(
        update, episode_id="ep", candidate_id="cand-5", clip_id="clip-5",
        clip_index=5, ordinal=0, current_memory=memory,
    )
    assert env2.stable_id == env1.stable_id  # UPDATE reuses the existing id, never re-derives one
    memory = apply_stamped_memory_delta(memory, env2)
    items = memory.character_knowledge["luca"]
    assert len(items) == 1
    assert items[0]["fact_summary"] == "corrected"
    assert items[0]["stable_id"] == env1.stable_id


# 9. Relationship field-level merge.
def test_relationship_field_level_merge_leaves_unspecified_fields_unchanged() -> None:
    memory = StoryMemory()
    first = ConfirmedRelationshipDelta(
        entity_a="luca", entity_b="alberto", resulting_trust="fragile",
        resulting_current_tension="unspoken debt", evidence_source="REVIEWER_CONFIRMATION",
        evidence_detail="y",
    )
    env1 = stamp_canonical_memory_delta(
        first, episode_id="ep", candidate_id="cand-1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    second = ConfirmedRelationshipDelta(
        entity_a="alberto", entity_b="luca", resulting_closeness="warming",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env2 = stamp_canonical_memory_delta(
        second, episode_id="ep", candidate_id="cand-2", clip_id="clip-2",
        clip_index=2, ordinal=0, current_memory=memory,
    )
    assert env2.stable_id == env1.stable_id  # order-independent pair key
    memory = apply_stamped_memory_delta(memory, env2)
    state = memory.relationship_state[relationship_pair_key("luca", "alberto")]
    assert state["closeness"] == "warming"
    assert state["trust"] == "fragile"  # untouched by the second confirmation
    assert state["current_tension"] == "unspoken debt"  # untouched


# 10. Unspoken-issue explicit clear semantics.
def test_resolved_unspoken_issue_clears_only_that_field() -> None:
    memory = StoryMemory()
    first = ConfirmedRelationshipDelta(
        entity_a="luca", entity_b="alberto", resulting_unspoken_issue="the debt",
        resulting_trust="fragile", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env1 = stamp_canonical_memory_delta(
        first, episode_id="ep", candidate_id="cand-1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    resolve = ConfirmedRelationshipDelta(
        entity_a="luca", entity_b="alberto", resolved_unspoken_issue=True,
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env2 = stamp_canonical_memory_delta(
        resolve, episode_id="ep", candidate_id="cand-2", clip_id="clip-2",
        clip_index=2, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env2)
    state = memory.relationship_state[relationship_pair_key("luca", "alberto")]
    assert "unspoken_issue" not in state
    assert state["trust"] == "fragile"  # untouched


# 11. Knowledge create/update/remove(retract).
def test_knowledge_create_update_retract_lifecycle() -> None:
    memory = StoryMemory()
    create = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="alberto", epistemic_status="WAS_TOLD",
        fact_summary="Marco knows astronomy", evidence_source="DIALOGUE_TURN",
        evidence_detail="Clip 3", evidence_dialogue_turn_order=1,
    )
    env1 = stamp_canonical_memory_delta(
        create, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=3, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    assert len(memory.character_knowledge["alberto"]) == 1

    update = ConfirmedKnowledgeDelta(
        operation="UPDATE", target_stable_id=env1.stable_id, entity_key="alberto",
        epistemic_status="KNOWS_TRUE", fact_summary="Marco is a real astronomy expert",
        evidence_source="ACTUAL_ENDING", evidence_detail="confirmed on screen",
    )
    env2 = stamp_canonical_memory_delta(
        update, episode_id="ep", candidate_id="c2", clip_id="clip-2",
        clip_index=4, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env2)
    assert len(memory.character_knowledge["alberto"]) == 1
    assert memory.character_knowledge["alberto"][0]["epistemic_status"] == "KNOWS_TRUE"

    retract = ConfirmedKnowledgeDelta(
        operation="RETRACT", target_stable_id=env1.stable_id, entity_key="alberto",
        epistemic_status="MISTAKEN", fact_summary="turned out to be wrong",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env3 = stamp_canonical_memory_delta(
        retract, episode_id="ep", candidate_id="c3", clip_id="clip-3",
        clip_index=5, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env3)
    assert "alberto" not in memory.character_knowledge


# 12. World fact create/correct/retract.
def test_world_fact_create_correct_retract_lifecycle() -> None:
    memory = StoryMemory()
    create = ConfirmedWorldFactDelta(
        operation="CREATE", fact_summary="The boat leaves at 7",
        evidence_source="APPROVED_ACTION", evidence_detail="schedule board shown on screen",
    )
    env1 = stamp_canonical_memory_delta(
        create, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    assert len(memory.established_facts) == 1

    correct = ConfirmedWorldFactDelta(
        operation="UPDATE", target_stable_id=env1.stable_id,
        fact_summary="The schedule changed; it leaves at 8",
        evidence_source="ACTUAL_ENDING", evidence_detail="updated board shown",
    )
    env2 = stamp_canonical_memory_delta(
        correct, episode_id="ep", candidate_id="c2", clip_id="clip-2",
        clip_index=2, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env2)
    assert len(memory.established_facts) == 1
    assert memory.established_facts[0]["fact_summary"] == "The schedule changed; it leaves at 8"

    retract = ConfirmedWorldFactDelta(
        operation="RETRACT", target_stable_id=env1.stable_id, fact_summary="never mind",
        evidence_source="WORLD_AUTHORITY_OVERRIDE", evidence_detail="y",
    )
    env3 = stamp_canonical_memory_delta(
        retract, episode_id="ep", candidate_id="c3", clip_id="clip-3",
        clip_index=3, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env3)
    assert memory.established_facts == ()


# 13. Promise create/resolve.
def test_promise_create_resolve_drops_from_live_projection() -> None:
    memory = StoryMemory()
    create = ConfirmedPromiseDelta(
        operation="CREATE", speaker="luca", target="alberto", content="show the telescope",
        evidence_source="DIALOGUE_TURN", evidence_detail="Clip 3", evidence_dialogue_turn_order=0,
    )
    env1 = stamp_canonical_memory_delta(
        create, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=3, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    assert len(memory.promises_and_commitments) == 1
    assert memory.promises_and_commitments[0]["status"] == "OPEN"

    resolve = ConfirmedPromiseDelta(
        operation="UPDATE", target_stable_id=env1.stable_id, resolution_status="FULFILLED",
        evidence_source="ACTUAL_ENDING", evidence_detail="telescope shown",
    )
    env2 = stamp_canonical_memory_delta(
        resolve, episode_id="ep", candidate_id="c2", clip_id="clip-6",
        clip_index=6, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env2)
    assert memory.promises_and_commitments == ()


# 14. Callback setup/payoff.
def test_callback_setup_payoff_drops_from_live_projection() -> None:
    memory = StoryMemory()
    setup = ConfirmedCallbackDelta(
        operation="CREATE", setup_summary="Luca mentions the old radio",
        evidence_source="DIALOGUE_TURN", evidence_detail="Clip 8", evidence_dialogue_turn_order=0,
    )
    env1 = stamp_canonical_memory_delta(
        setup, episode_id="ep", candidate_id="c1", clip_id="clip-8",
        clip_index=8, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    assert len(memory.callbacks) == 1

    payoff = ConfirmedCallbackDelta(
        operation="UPDATE", target_stable_id=env1.stable_id,
        payoff_summary="The radio finally works", evidence_source="ACTUAL_ENDING",
        evidence_detail="radio plays on screen",
    )
    env2 = stamp_canonical_memory_delta(
        payoff, episode_id="ep", candidate_id="c2", clip_id="clip-9",
        clip_index=9, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env2)
    assert memory.callbacks == ()


# 15. Thread open/update/resolve.
def test_thread_open_update_resolve_lifecycle() -> None:
    memory = StoryMemory()
    open_ = ConfirmedThreadDelta(
        operation="CREATE", summary="Why did Luca really leave home?",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env1 = stamp_canonical_memory_delta(
        open_, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env1)
    assert len(memory.unresolved_threads) == 1
    assert memory.unresolved_threads[0].status == "OPEN"

    develop = ConfirmedThreadDelta(
        operation="UPDATE", target_stable_id=env1.stable_id, status="DEVELOPING",
        current_state="Alberto starts to suspect there's more to it",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env2 = stamp_canonical_memory_delta(
        develop, episode_id="ep", candidate_id="c2", clip_id="clip-5",
        clip_index=5, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env2)
    assert len(memory.unresolved_threads) == 1
    assert memory.unresolved_threads[0].status == "DEVELOPING"
    assert memory.unresolved_threads[0].summary == "Why did Luca really leave home?"  # preserved

    resolve = ConfirmedThreadDelta(
        operation="UPDATE", target_stable_id=env1.stable_id, status="RESOLVED",
        current_state="Luca finally explains everything",
        evidence_source="ACTUAL_ENDING", evidence_detail="y",
    )
    env3 = stamp_canonical_memory_delta(
        resolve, episode_id="ep", candidate_id="c3", clip_id="clip-9",
        clip_index=9, ordinal=0, current_memory=memory,
    )
    memory = apply_stamped_memory_delta(memory, env3)
    assert memory.unresolved_threads == ()


# 16. Duplicate semantic event application is deterministic/idempotent at
# the pure projection level.
def test_applying_the_same_stamped_envelope_twice_is_idempotent() -> None:
    memory = StoryMemory()
    create = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="x", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    envelope = stamp_canonical_memory_delta(
        create, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    once = apply_stamped_memory_delta(memory, envelope)
    twice = apply_stamped_memory_delta(once, envelope)
    assert once == twice
    assert len(twice.character_knowledge["luca"]) == 1


# 17. Event schema version 1 replay.
def test_apply_event_dispatches_memory_delta_confirmed_via_apply_stamped_memory_delta() -> None:
    memory = StoryMemory()
    create = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="luca", epistemic_status="WAS_TOLD",
        fact_summary="x", evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    envelope = stamp_canonical_memory_delta(
        create, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory,
    )
    fake_event = _fake_event(StoryEventType.MEMORY_DELTA_CONFIRMED, envelope.model_dump(mode="json"))
    _, new_memory, _, _ = _apply_event(None, memory, StoryClockSnapshot(), None, fake_event)
    assert "luca" in new_memory.character_knowledge


# 18. Unknown event schema version fails clearly.
def test_unknown_memory_event_schema_version_raises() -> None:
    bad_payload = {
        "memory_event_schema_version": 2,
        "episode_id": "ep", "candidate_id": "c1", "clip_id": "clip-1", "clip_index": 1,
        "stable_id": "abc",
        "delta": {
            "kind": "KNOWLEDGE_DELTA", "operation": "CREATE", "entity_key": "luca",
            "epistemic_status": "WAS_TOLD", "fact_summary": "x",
            "evidence_source": "REVIEWER_CONFIRMATION", "evidence_detail": "y",
        },
    }
    with pytest.raises(ValidationError):
        # Literal[1] on memory_event_schema_version rejects an unknown
        # version at the Pydantic layer before it can ever be misapplied.
        CanonicalMemoryDeltaEventPayloadV1.model_validate(bad_payload)


# 19. Incremental projection == full replay.
def test_incremental_application_equals_full_replay_over_a_sequence() -> None:
    memory_incremental = StoryMemory()
    envelopes: list[CanonicalMemoryDeltaEventPayloadV1] = []

    fact = ConfirmedKnowledgeDelta(
        operation="CREATE", entity_key="alberto", epistemic_status="WAS_TOLD",
        fact_summary="Marco knows astronomy", evidence_source="DIALOGUE_TURN",
        evidence_detail="Clip 1", evidence_dialogue_turn_order=0,
    )
    env1 = stamp_canonical_memory_delta(
        fact, episode_id="ep", candidate_id="c1", clip_id="clip-1",
        clip_index=1, ordinal=0, current_memory=memory_incremental,
    )
    memory_incremental = apply_stamped_memory_delta(memory_incremental, env1)
    envelopes.append(env1)

    tension = ConfirmedRelationshipDelta(
        entity_a="luca", entity_b="alberto", resulting_current_tension="rising",
        evidence_source="REVIEWER_CONFIRMATION", evidence_detail="y",
    )
    env2 = stamp_canonical_memory_delta(
        tension, episode_id="ep", candidate_id="c2", clip_id="clip-2",
        clip_index=2, ordinal=0, current_memory=memory_incremental,
    )
    memory_incremental = apply_stamped_memory_delta(memory_incremental, env2)
    envelopes.append(env2)

    promise = ConfirmedPromiseDelta(
        operation="CREATE", speaker="luca", target="alberto", content="show the telescope",
        evidence_source="DIALOGUE_TURN", evidence_detail="Clip 3", evidence_dialogue_turn_order=0,
    )
    env3 = stamp_canonical_memory_delta(
        promise, episode_id="ep", candidate_id="c3", clip_id="clip-3",
        clip_index=3, ordinal=0, current_memory=memory_incremental,
    )
    memory_incremental = apply_stamped_memory_delta(memory_incremental, env3)
    envelopes.append(env3)

    # Full replay from a fresh StoryMemory(), using ONLY _apply_event (the
    # exact function real event replay uses), applied in event order.
    memory_replayed = StoryMemory()
    clock = StoryClockSnapshot()
    for env in envelopes:
        fake_event = _fake_event(StoryEventType.MEMORY_DELTA_CONFIRMED, env.model_dump(mode="json"))
        _, memory_replayed, clock, _ = _apply_event(None, memory_replayed, clock, None, fake_event)

    assert memory_replayed == memory_incremental


# 20. Existing pre-B3 StoryEvent sequences replay unchanged.
def test_pre_b3_event_types_replay_identically_with_new_branch_present() -> None:
    memory = StoryMemory()
    clock = StoryClockSnapshot()
    pacing = None

    clock_event = _fake_event(
        StoryEventType.CANONICAL_STATE_UPDATED,
        {"clock": StoryClockSnapshot(story_elapsed_sec=12.0).model_dump(mode="json")},
    )
    _, memory, clock, pacing = _apply_event(None, memory, clock, pacing, clock_event)
    assert clock.story_elapsed_sec == 12.0
    assert memory == StoryMemory()  # untouched by an event type the new branch doesn't handle


def test_actor_type_and_story_event_payload_shapes_unaffected() -> None:
    # No behavior change to the pre-existing StoryEventPayload/StoryActorType
    # contract -- only a new StoryEventType value and a new _apply_event
    # branch were added.
    assert StoryActorType.SYSTEM.value == "SYSTEM"
    assert StoryEventType.MEMORY_DELTA_CONFIRMED.value == "MEMORY_DELTA_CONFIRMED"


# 23/24. No LLMClipProposal schema change; no H3 prompt/golden change --
# verified by the unchanged full pytest/golden suite in the acceptance
# report, not re-asserted here (this file is deliberately scoped to the
# new story/schemas.py + story/memory_updates.py + story/events.py surface
# only, per the authorization's B3-1 file scope).
