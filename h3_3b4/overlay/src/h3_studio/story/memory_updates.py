"""LF2-R4T-F14-B3-1 -- pure, DB-free canonical narrative-state merge logic.

Two-stage design, so incremental application (at approval time) and full
replay (from the StoryEvent log) are provably identical -- both call
``apply_stamped_memory_delta`` on an already-stamped envelope:

1. ``stamp_canonical_memory_delta`` resolves backend-owned identity
   (episode/candidate/clip provenance, and either a freshly generated
   ``stable_id`` for CREATE or a verified-existing one for UPDATE/RETRACT)
   from a reviewer-confirmed ``ConfirmedMemoryDeltaInput``. This runs ONCE,
   at approval time, before the resulting envelope is persisted as a
   StoryEvent payload.
2. ``apply_stamped_memory_delta`` merges an already-stamped envelope into a
   ``StoryMemory`` projection. This is the ONLY function ``_apply_event``'s
   MEMORY_DELTA_CONFIRMED branch calls, both for a live event just appended
   and for every historical event during full replay.

No DB/session access anywhere in this module -- ``current_memory`` is always
passed in as an already-loaded ``StoryMemory`` object, and every function
here is a pure ``(...) -> StoryMemory`` (or identity-string) transform.
"""

from __future__ import annotations

import hashlib

from h3_studio.story.schemas import (
    CanonicalMemoryDeltaEventPayloadV1,
    ConfirmedCallbackDelta,
    ConfirmedKnowledgeDelta,
    ConfirmedMemoryDeltaInput,
    ConfirmedPromiseDelta,
    ConfirmedRelationshipDelta,
    ConfirmedThreadDelta,
    ConfirmedWorldFactDelta,
    StoryMemory,
    UnresolvedThread,
)


class MemoryDeltaError(ValueError):
    """A confirmed memory delta could not be stamped or applied safely."""


def generate_stable_memory_id(
    *, episode_id: str, candidate_id: str, kind: str, canonical_subject: str, ordinal: int
) -> str:
    """Deterministic backend-generated identity for a newly CREATEd item.

    Derived ONLY from immutable identity/ordinal inputs -- never from
    free-text content (a corrected fact_summary must never change its
    stable_id; see stamp_canonical_memory_delta's UPDATE/RETRACT path,
    which reuses the caller-referenced existing id instead of generating a
    new one).
    """
    raw = f"{episode_id}:{candidate_id}:{kind}:{canonical_subject}:{ordinal}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def relationship_pair_key(entity_a: str, entity_b: str) -> str:
    """Stable, order-independent pair identity. Sorted string join -- never
    a frozenset (frozenset iteration order is not a durable serialization
    contract)."""
    return ":".join(sorted((entity_a, entity_b)))


def _canonical_subject_for_creation(delta: ConfirmedMemoryDeltaInput) -> str:
    if isinstance(delta, ConfirmedKnowledgeDelta):
        return delta.entity_key
    if isinstance(delta, ConfirmedPromiseDelta):
        return f"{delta.speaker}|{delta.target}"
    return ""


def _target_exists(memory: StoryMemory, delta: ConfirmedMemoryDeltaInput) -> bool:
    target = getattr(delta, "target_stable_id", None)
    if isinstance(delta, ConfirmedKnowledgeDelta):
        return any(
            isinstance(item, dict) and item.get("stable_id") == target
            for item in memory.character_knowledge.get(delta.entity_key, [])
        )
    if isinstance(delta, ConfirmedWorldFactDelta):
        return any(item.get("stable_id") == target for item in memory.established_facts)
    if isinstance(delta, ConfirmedPromiseDelta):
        return any(item.get("stable_id") == target for item in memory.promises_and_commitments)
    if isinstance(delta, ConfirmedCallbackDelta):
        return any(item.get("stable_id") == target for item in memory.callbacks)
    if isinstance(delta, ConfirmedThreadDelta):
        return any(thread.thread_id == target for thread in memory.unresolved_threads)
    return False


def stamp_canonical_memory_delta(
    delta: ConfirmedMemoryDeltaInput,
    *,
    episode_id: str,
    candidate_id: str,
    clip_id: str,
    clip_index: int,
    ordinal: int,
    current_memory: StoryMemory,
) -> CanonicalMemoryDeltaEventPayloadV1:
    """Resolve backend-owned identity/provenance for one confirmed delta.

    - ``ConfirmedRelationshipDelta`` always resolves to its backend-derived
      sorted-pair key (no CREATE/UPDATE distinction -- confirming current
      relationship state is idempotent by pair).
    - A CREATE operation gets a fresh ``generate_stable_memory_id`` --
      caller input never controls new canonical identity.
    - An UPDATE/RETRACT operation must reference an existing item in
      ``current_memory`` (verified here, not assumed) -- raises
      MemoryDeltaError, never silently creates a new item under a
      corrected id, if the target cannot be found.
    """
    if isinstance(delta, ConfirmedRelationshipDelta):
        stable_id = relationship_pair_key(delta.entity_a, delta.entity_b)
    elif getattr(delta, "operation", None) == "CREATE":
        stable_id = generate_stable_memory_id(
            episode_id=episode_id,
            candidate_id=candidate_id,
            kind=delta.kind,
            canonical_subject=_canonical_subject_for_creation(delta),
            ordinal=ordinal,
        )
    else:
        target = getattr(delta, "target_stable_id", None)
        if not target:
            # Unreachable given each delta model's own validators, but keep
            # this a hard error rather than a silent id="" fallback.
            raise MemoryDeltaError(f"{delta.kind} {delta.operation} is missing target_stable_id")
        if not _target_exists(current_memory, delta):
            raise MemoryDeltaError(
                f"{delta.kind} {delta.operation} references unknown target_stable_id={target!r} "
                "-- it must match an item already present in current canonical memory"
            )
        stable_id = target

    return CanonicalMemoryDeltaEventPayloadV1(
        episode_id=str(episode_id),
        candidate_id=str(candidate_id),
        clip_id=str(clip_id),
        clip_index=clip_index,
        stable_id=stable_id,
        delta=delta,
    )


def apply_stamped_memory_delta(
    memory: StoryMemory, envelope: CanonicalMemoryDeltaEventPayloadV1
) -> StoryMemory:
    """Merge one already-stamped envelope into a StoryMemory projection.

    The ONLY function used by both live application and full replay -- see
    module docstring. Deterministic and idempotent: applying the identical
    envelope twice in a row produces the identical resulting StoryMemory
    (verified by dedicated tests), since every merge below removes any
    prior entry under the same stable_id before (optionally) re-adding it.
    """
    if envelope.memory_event_schema_version != 1:
        raise MemoryDeltaError(
            f"unsupported memory_event_schema_version={envelope.memory_event_schema_version} "
            "-- refusing to guess how to apply an unknown envelope shape"
        )
    delta = envelope.delta
    stable_id = envelope.stable_id
    if isinstance(delta, ConfirmedKnowledgeDelta):
        return _apply_knowledge(memory, stable_id, delta, envelope.clip_index)
    if isinstance(delta, ConfirmedWorldFactDelta):
        return _apply_world_fact(memory, stable_id, delta, envelope.clip_index)
    if isinstance(delta, ConfirmedRelationshipDelta):
        return _apply_relationship(memory, stable_id, delta)
    if isinstance(delta, ConfirmedPromiseDelta):
        return _apply_promise(memory, stable_id, delta, envelope.clip_index)
    if isinstance(delta, ConfirmedCallbackDelta):
        return _apply_callback(memory, stable_id, delta, envelope.clip_index)
    if isinstance(delta, ConfirmedThreadDelta):
        return _apply_thread(memory, stable_id, delta, envelope.clip_index)
    raise MemoryDeltaError(f"unsupported delta kind {delta.kind!r}")  # pragma: no cover -- union is exhaustive


def _apply_knowledge(
    memory: StoryMemory, stable_id: str, delta: ConfirmedKnowledgeDelta, clip_index: int
) -> StoryMemory:
    items = [
        item for item in memory.character_knowledge.get(delta.entity_key, [])
        if not (isinstance(item, dict) and item.get("stable_id") == stable_id)
    ]
    if delta.operation != "RETRACT":
        items.append({
            "stable_id": stable_id,
            "epistemic_status": delta.epistemic_status,
            "fact_summary": delta.fact_summary,
            "evidence_detail": delta.evidence_detail,
            "source_clip_index": clip_index,
        })
    new_knowledge = dict(memory.character_knowledge)
    if items:
        new_knowledge[delta.entity_key] = items
    else:
        new_knowledge.pop(delta.entity_key, None)
    return memory.model_copy(update={"character_knowledge": new_knowledge})


def _apply_world_fact(
    memory: StoryMemory, stable_id: str, delta: ConfirmedWorldFactDelta, clip_index: int
) -> StoryMemory:
    existing = next(
        (
            item
            for item in memory.established_facts
            if isinstance(item, dict) and item.get("stable_id") == stable_id
        ),
        None,
    )
    facts = [item for item in memory.established_facts if item.get("stable_id") != stable_id]
    if delta.operation != "RETRACT":
        # UPDATE without a newly supplied scope preserves an existing scope.
        # This avoids silently widening a scoped canonical fact merely
        # because a reviewer corrected its text. Explicit null remains an
        # auditable request to make the item legacy-inclusive.
        related_entity_keys = delta.related_entity_keys
        if "related_entity_keys" not in delta.model_fields_set and isinstance(existing, dict):
            related_entity_keys = existing.get("related_entity_keys")
        fact = {
            "stable_id": stable_id,
            "fact_summary": delta.fact_summary,
            "evidence_detail": delta.evidence_detail,
            "source_clip_index": clip_index,
        }
        if related_entity_keys is not None:
            fact["related_entity_keys"] = list(related_entity_keys)
        facts.append(fact)
    return memory.model_copy(update={"established_facts": tuple(facts)})


def _apply_relationship(
    memory: StoryMemory, pair_key: str, delta: ConfirmedRelationshipDelta
) -> StoryMemory:
    current = dict(memory.relationship_state.get(pair_key, {}))
    if delta.resulting_closeness is not None:
        current["closeness"] = delta.resulting_closeness
    if delta.resulting_trust is not None:
        current["trust"] = delta.resulting_trust
    if delta.resulting_current_tension is not None:
        current["current_tension"] = delta.resulting_current_tension
    if delta.resolved_unspoken_issue:
        current.pop("unspoken_issue", None)
    elif delta.resulting_unspoken_issue is not None:
        current["unspoken_issue"] = delta.resulting_unspoken_issue
    if delta.resulting_current_bid is not None:
        current["current_bid"] = delta.resulting_current_bid
    entity_a, entity_b = sorted((delta.entity_a, delta.entity_b))
    current["entity_a"], current["entity_b"] = entity_a, entity_b
    new_state = dict(memory.relationship_state)
    new_state[pair_key] = current
    return memory.model_copy(update={"relationship_state": new_state})


def _apply_promise(
    memory: StoryMemory, stable_id: str, delta: ConfirmedPromiseDelta, clip_index: int
) -> StoryMemory:
    items = [item for item in memory.promises_and_commitments if item.get("stable_id") != stable_id]
    if delta.operation == "CREATE":
        items.append({
            "stable_id": stable_id, "speaker": delta.speaker, "target": delta.target,
            "content": delta.content, "status": "OPEN", "source_clip_index": clip_index,
        })
    # UPDATE (resolution): dropped from the live projection -- resolved
    # items are not accumulated forever, per the B3 bounded-growth rules.
    # Full history remains in the StoryEvent log.
    return memory.model_copy(update={"promises_and_commitments": tuple(items)})


def _apply_callback(
    memory: StoryMemory, stable_id: str, delta: ConfirmedCallbackDelta, clip_index: int
) -> StoryMemory:
    items = [item for item in memory.callbacks if item.get("stable_id") != stable_id]
    if delta.operation == "CREATE":
        callback: dict[str, object] = {
            "stable_id": stable_id, "setup_summary": delta.setup_summary,
            "status": "SETUP", "source_clip_index": clip_index,
        }
        if delta.related_entity_keys is not None:
            callback["related_entity_keys"] = list(delta.related_entity_keys)
        items.append(callback)
    # UPDATE (payoff): dropped from the live projection, same rule as promises.
    return memory.model_copy(update={"callbacks": tuple(items)})


def _apply_thread(
    memory: StoryMemory, stable_id: str, delta: ConfirmedThreadDelta, clip_index: int
) -> StoryMemory:
    existing = next((t for t in memory.unresolved_threads if t.thread_id == stable_id), None)
    threads = [t for t in memory.unresolved_threads if t.thread_id != stable_id]
    if delta.operation == "CREATE":
        threads.append(UnresolvedThread(
            thread_id=stable_id,
            summary=delta.summary or "",
            status="OPEN",
            introduced_clip_index=clip_index,
            priority=delta.priority or "MEDIUM",
            current_state=delta.summary or "",
            related_entity_keys=delta.related_entity_keys,
        ))
    elif delta.status != "RESOLVED":
        if existing is None:  # pragma: no cover -- stamp-time verification guarantees this
            raise MemoryDeltaError(f"THREAD_DELTA UPDATE target {stable_id!r} not found during apply")
        changes: dict[str, object] = {
            "status": delta.status,
            "current_state": delta.current_state or existing.current_state,
            "priority": delta.priority or existing.priority,
        }
        if "related_entity_keys" in delta.model_fields_set:
            changes["related_entity_keys"] = delta.related_entity_keys
        threads.append(existing.model_copy(update=changes))
    # RESOLVED: dropped from the live projection, same rule as promises/callbacks.
    return memory.model_copy(update={"unresolved_threads": tuple(threads)})
