"""LF2-R4T-F14-B3-2 -- wire confirmed memory deltas into candidate approval.

Everything here runs BEFORE any canonical mutation inside
``commit_verified_candidate_approval`` (candidate_approval.py): entity
identity resolution, evidence-reference validation, duplicate-target
rejection, and stamping. Raising ``CandidateApprovalError`` from any
function here happens before ``candidate.status``/``clip.status``/
``StoryLedgerEntry`` are touched, so the existing transaction/rollback
mechanism in ``commit_verified_candidate_approval`` fails the WHOLE
approval atomically -- no partial canonical truth.

Uses the F14-B3-1 pure functions (``stamp_canonical_memory_delta``/
``apply_stamped_memory_delta``) as the single source of truth for both the
StoryEvent payloads this module stamps AND the ``actual_ending_state``
enrichment it derives -- never a second, independently-reinterpreted
representation (F14-B3-2 authorization sec. 20).
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter

from h3_studio.production.speaker_binding import (
    SpeakerBinding,
    build_identity_resolution_map,
    resolve_character_identity,
)
from h3_studio.story.memory_updates import (
    MemoryDeltaError,
    apply_stamped_memory_delta,
    relationship_pair_key,
    stamp_canonical_memory_delta,
)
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
)

_MEMORY_DELTA_ADAPTER: TypeAdapter[ConfirmedMemoryDeltaInput] = TypeAdapter(ConfirmedMemoryDeltaInput)

if TYPE_CHECKING:
    from h3_studio.db.models import Candidate


class MemoryDeltaApprovalError(ValueError):
    """A confirmed_memory_deltas batch failed validation before any
    canonical mutation. Caught and re-raised as CandidateApprovalError by
    the caller so it shares the exact same rollback path as every other
    approval-time failure."""


def memory_proposal_id(delta: ConfirmedMemoryDeltaInput) -> str:
    """Stable identity for one planner proposal, derived from its typed data."""
    payload = json.dumps(delta.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def proposed_memory_deltas_for_candidate(candidate: Candidate) -> tuple[dict[str, Any], ...]:
    """Expose proposal evidence without creating a second memory authority."""
    raw = (candidate.clip_spec_json or {}).get("proposed_memory_deltas")
    if not isinstance(raw, list):
        return ()
    proposals: list[dict[str, Any]] = []
    for item in raw:
        try:
            delta = _MEMORY_DELTA_ADAPTER.validate_python(item)
        except Exception:
            # The executable ClipSpec validator remains the authoritative
            # validation boundary; malformed historical evidence is visible.
            proposals.append({"proposal_id": "INVALID", "delta": item})
            continue
        proposals.append({"proposal_id": memory_proposal_id(delta), "delta": delta.model_dump(mode="json")})
    return tuple(proposals)


def resolve_selected_memory_proposals(
    candidate: Candidate, proposal_ids: tuple[str, ...]
) -> tuple[ConfirmedMemoryDeltaInput, ...]:
    """Resolve explicit reviewer selections to existing typed delta inputs."""
    if not proposal_ids:
        return ()
    available = {item["proposal_id"]: item.get("delta") for item in proposed_memory_deltas_for_candidate(candidate)}
    missing = [item for item in proposal_ids if item not in available or available[item] == "INVALID"]
    if missing:
        raise MemoryDeltaApprovalError(
            "MEMORY_PROPOSAL_ID_UNRESOLVED: " + ", ".join(missing)
        )
    if len(set(proposal_ids)) != len(proposal_ids):
        raise MemoryDeltaApprovalError("MEMORY_PROPOSAL_ID_DUPLICATE")
    return tuple(_MEMORY_DELTA_ADAPTER.validate_python(available[item]) for item in proposal_ids)


def _validate_no_duplicate_targets(deltas: tuple[ConfirmedMemoryDeltaInput, ...]) -> None:
    """LF2-R4T-F14-B3-2 sec. 11: reject contradictory duplicate operations
    within one approval, rather than depending on event ordering to decide
    which conflicting confirmation wins."""
    seen_pairs: set[str] = set()
    seen_targets: set[tuple[str, str]] = set()
    for delta in deltas:
        if isinstance(delta, ConfirmedRelationshipDelta):
            pair = relationship_pair_key(delta.entity_a, delta.entity_b)
            if pair in seen_pairs:
                raise MemoryDeltaApprovalError(
                    f"duplicate RELATIONSHIP_DELTA for pair {pair!r} within one approval"
                )
            seen_pairs.add(pair)
            continue
        operation = getattr(delta, "operation", None)
        target = getattr(delta, "target_stable_id", None)
        if operation != "CREATE" and target:
            key = (delta.kind, target)
            if key in seen_targets:
                raise MemoryDeltaApprovalError(
                    f"duplicate {delta.kind} operation targeting target_stable_id={target!r} "
                    "within one approval"
                )
            seen_targets.add(key)


def _resolved_identity_map(candidate: Candidate) -> tuple[dict[str, str], dict[int, str]]:
    """LF2-R4T-F14-B3-2 sec. 6: real Entity-authority validation, reusing
    the F14-B2 identity machinery against THIS Candidate's own locked
    bindings (production/speaker_binding.py) -- never list order, subject
    ordering alone, left/right, screen position, or reference-slot order."""
    raw_bindings = (candidate.clip_spec_json or {}).get("bindings")
    bindings: list[SpeakerBinding] = []
    if isinstance(raw_bindings, list):
        for item in raw_bindings:
            if not isinstance(item, dict):
                continue
            try:
                bindings.append(SpeakerBinding.model_validate(item))
            except Exception as exc:
                raise MemoryDeltaApprovalError(
                    f"Candidate has a malformed speaker binding record: {exc}"
                ) from exc
    return build_identity_resolution_map(bindings)


def _resolve_or_raise(raw: str, by_raw: dict[str, str], by_index: dict[int, str]) -> str:
    resolved = resolve_character_identity(raw, by_raw, by_index)
    if resolved is None:
        raise MemoryDeltaApprovalError(
            f"confirmed memory delta references unresolvable entity {raw!r} -- it does not "
            "match any speaker_key/entity_key/character_label/subject_key on this Candidate's "
            "locked reference authority. Refusing to guess -- no unknown entity may enter canon."
        )
    return resolved


def _resolve_related_entity_keys(
    raw_keys: tuple[str, ...] | None,
    by_raw: dict[str, str],
    by_index: dict[int, str],
) -> tuple[str, ...] | None:
    """Resolve reviewer-confirmed relevance scope through locked authority.

    Scope is deliberately separate from truth semantics. Its only job is to
    select the canonical item for a future Planner view. Unknown identities
    fail before any event/ledger/canonical mutation.
    """
    if raw_keys is None:
        return None
    resolved = tuple(_resolve_or_raise(raw, by_raw, by_index) for raw in raw_keys)
    if len({item.casefold() for item in resolved}) != len(resolved):
        raise MemoryDeltaApprovalError(
            "related_entity_keys resolve to duplicate canonical Entity.key values"
        )
    return resolved


def _canonicalize_delta_entities(
    delta: ConfirmedMemoryDeltaInput, by_raw: dict[str, str], by_index: dict[int, str]
) -> ConfirmedMemoryDeltaInput:
    """Re-validate the delta with every entity field replaced by its
    resolved canonical Entity.key -- uses model_validate (not model_copy)
    so every field validator (including the entity_a != entity_b check)
    re-runs against the resolved values."""
    if isinstance(delta, ConfirmedKnowledgeDelta):
        resolved = _resolve_or_raise(delta.entity_key, by_raw, by_index)
        return ConfirmedKnowledgeDelta.model_validate({**delta.model_dump(), "entity_key": resolved})
    if isinstance(delta, ConfirmedRelationshipDelta):
        resolved_a = _resolve_or_raise(delta.entity_a, by_raw, by_index)
        resolved_b = _resolve_or_raise(delta.entity_b, by_raw, by_index)
        return ConfirmedRelationshipDelta.model_validate(
            {**delta.model_dump(), "entity_a": resolved_a, "entity_b": resolved_b}
        )
    if isinstance(delta, ConfirmedPromiseDelta) and delta.operation == "CREATE":
        resolved_speaker = _resolve_or_raise(delta.speaker or "", by_raw, by_index)
        resolved_target = _resolve_or_raise(delta.target or "", by_raw, by_index)
        return ConfirmedPromiseDelta.model_validate(
            {**delta.model_dump(), "speaker": resolved_speaker, "target": resolved_target}
        )
    if isinstance(delta, (ConfirmedWorldFactDelta, ConfirmedCallbackDelta, ConfirmedThreadDelta)):
        resolved_scope = _resolve_related_entity_keys(
            delta.related_entity_keys,
            by_raw,
            by_index,
        )
        payload = delta.model_dump()
        if "related_entity_keys" in delta.model_fields_set:
            payload["related_entity_keys"] = resolved_scope
        else:
            payload.pop("related_entity_keys", None)
        if isinstance(delta, ConfirmedWorldFactDelta):
            return ConfirmedWorldFactDelta.model_validate(payload)
        if isinstance(delta, ConfirmedCallbackDelta):
            return ConfirmedCallbackDelta.model_validate(payload)
        return ConfirmedThreadDelta.model_validate(payload)
    return delta  # Promise-UPDATE carries no entity fields beyond its target identity


def _validate_evidence(delta: ConfirmedMemoryDeltaInput, candidate: Candidate) -> None:
    """LF2-R4T-F14-B3-2 sec. 8. ACTUAL_ENDING is verified by the caller
    (commit_verified_candidate_approval already requires a non-empty
    actual_ending_state before this module is ever reached). WORLD_
    AUTHORITY_OVERRIDE requires no further evidence by design -- it is
    already an explicit, auditable reviewer judgment call, never presented
    as dialogue/deterministic proof."""
    spec = candidate.clip_spec_json or {}
    source = delta.evidence_source
    if source == "DIALOGUE_TURN":
        valid_orders = {
            turn.get("order") for turn in spec.get("dialogue_turns", ())
            if isinstance(turn, dict)
        }
        order = getattr(delta, "evidence_dialogue_turn_order", None)
        if order not in valid_orders:
            raise MemoryDeltaApprovalError(
                f"evidence_dialogue_turn_order={order!r} does not match any dialogue_turns[*].order "
                f"on this Candidate (valid orders: {sorted(o for o in valid_orders if o is not None)})"
            )
    elif source == "APPROVED_ACTION":
        # LF2-R4T-F14-B3-2 sec. 8: the only real, currently-verifiable
        # surface for this evidence source is ClipSpec.actions -- a
        # required (min_length=1), always-non-empty free-text field, so
        # this check is structurally close to a tautology today. Documented
        # honestly in the acceptance report rather than presented as a
        # strong check: there is no separate, discrete action-evidence log
        # in the current data model to validate against.
        if not spec.get("actions"):
            raise MemoryDeltaApprovalError(
                "APPROVED_ACTION evidence requires a non-empty actions field on this Candidate"
            )


def validate_and_stamp_confirmed_memory_deltas(
    deltas: tuple[ConfirmedMemoryDeltaInput, ...],
    *,
    episode_id: str,
    candidate: Candidate,
    clip_id: str,
    clip_index: int,
    current_memory: StoryMemory,
) -> tuple[list[CanonicalMemoryDeltaEventPayloadV1], StoryMemory]:
    """Validate a whole confirmed_memory_deltas batch and stamp every entry.

    Returns ``(stamped_envelopes, resulting_memory)`` -- ``resulting_memory``
    is the StoryMemory that would result from applying every envelope in
    order (computed via the same pure ``apply_stamped_memory_delta`` the
    real StoryEvent append path uses), used ONLY to derive the
    actual_ending_state enrichment (see build_actual_ending_state_
    enrichment) -- the real, authoritative StoryMemory write still happens
    exactly once, via story/events.py::append_story_event.

    Deterministic ordinal convention: 0-based, the delta's position in
    ``deltas`` (request/persisted order) -- never client-supplied.
    """
    if not deltas:
        return [], current_memory
    _validate_no_duplicate_targets(deltas)
    by_raw, by_index = _resolved_identity_map(candidate)

    envelopes: list[CanonicalMemoryDeltaEventPayloadV1] = []
    memory = current_memory
    for ordinal, raw_delta in enumerate(deltas):
        _validate_evidence(raw_delta, candidate)
        canonical_delta = _canonicalize_delta_entities(raw_delta, by_raw, by_index)
        try:
            envelope = stamp_canonical_memory_delta(
                canonical_delta,
                episode_id=episode_id,
                candidate_id=str(candidate.id),
                clip_id=clip_id,
                clip_index=clip_index,
                ordinal=ordinal,
                current_memory=memory,
            )
        except MemoryDeltaError as exc:
            raise MemoryDeltaApprovalError(str(exc)) from exc
        memory = apply_stamped_memory_delta(memory, envelope)
        envelopes.append(envelope)
    return envelopes, memory


def build_actual_ending_state_enrichment(
    canonical_deltas: list[ConfirmedMemoryDeltaInput], resulting_memory: StoryMemory
) -> dict[str, Any]:
    """Derive actual_ending_state additions from the SAME validated deltas
    and resulting projection used for the StoryEvents -- never a second,
    independently-reinterpreted representation (sec. 20)."""
    character_states: dict[str, Any] = {}
    for delta in canonical_deltas:
        if isinstance(delta, ConfirmedKnowledgeDelta):
            items = resulting_memory.character_knowledge.get(delta.entity_key, [])
            character_states[delta.entity_key] = {
                "knowledge": [item["fact_summary"] for item in items if isinstance(item, dict)]
            }
    relationship_states: dict[str, dict[str, Any]] = {}
    for delta in canonical_deltas:
        if isinstance(delta, ConfirmedRelationshipDelta):
            pair_key = relationship_pair_key(delta.entity_a, delta.entity_b)
            state = resulting_memory.relationship_state.get(pair_key)
            if state:
                relationship_states[pair_key] = dict(state)
    return {
        "character_states": character_states,
        "relationship_states": list(relationship_states.values()),
    }


def merge_actual_ending_state_enrichment(
    actual_ending_state: dict[str, Any], enrichment: dict[str, Any]
) -> dict[str, Any]:
    """Merge build_actual_ending_state_enrichment's output into a real
    actual_ending_state dict, additively -- never clobbering an existing
    character_states/relationship_states entry the reviewer/render already
    supplied for an untouched field or entity/pair."""
    merged = deepcopy(actual_ending_state)
    char_states = dict(merged.get("character_states") or {})
    for entity_key, additions in enrichment["character_states"].items():
        existing = dict(char_states.get(entity_key) or {})
        existing.update(additions)
        char_states[entity_key] = existing
    if char_states:
        merged["character_states"] = char_states

    by_pair: dict[str, dict[str, Any]] = {}
    for item in merged.get("relationship_states") or ():
        if isinstance(item, dict) and item.get("entity_a") and item.get("entity_b"):
            by_pair[relationship_pair_key(item["entity_a"], item["entity_b"])] = item
    for item in enrichment["relationship_states"]:
        by_pair[relationship_pair_key(item["entity_a"], item["entity_b"])] = item
    if by_pair:
        merged["relationship_states"] = list(by_pair.values())
    return merged
