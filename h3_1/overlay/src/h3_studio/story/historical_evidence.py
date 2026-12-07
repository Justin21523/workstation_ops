"""PR-3A: bounded, deterministic retrieval of approved historical evidence.

The live StoryPacket window (``story/packet.py``) only carries the last 5
accepted Clips as raw per-Clip detail (purpose/actions/actual_ending_state);
everything older is available to planning only through the already-unbounded
``StoryMemory``/merged ``story_state_ledgers`` current-state projections.
Those two carry *current* durable facts, not *which specific older Clip*
established or last touched an entity -- that per-Clip detail is otherwise
unrecoverable once an entity ages out of the 5-Clip window without ever
being promoted to a ``Confirmed*Delta``.

This module retrieves that missing per-Clip detail back from
``StoryLedgerEntry`` -- a table populated ONLY inside ``approve_candidate``
(see ``production/candidate_approval.py``), so every row here is, by
construction, approved/canonical evidence. A REJECTED or FAILED Candidate
never produces a row. This is not a second memory system: it is a read-only
projection over the same durable evidence ``StoryMemory``/the merged
ledgers are themselves built from, scoped to a specific older Clip instead
of "current state." Retrieved evidence is additive historical context,
never authoritative over ``StoryMemory``'s current, reducer-produced state.

Deterministic by design: no embeddings, no vector search, no LLM ranking.
Matching is exact-key structured-field lookup against
``StoryLedgerEntry.context_json``'s normalized character/relationship/prop
ledgers (see ``story/story_state_ledger.py``), ordered by ``clip_index``
descending (most recent first) with a stable tiebreak, and bounded by
``MAX_RETRIEVED_EVIDENCE_ITEMS``/``MAX_EVIDENCE_TEXT_CHARS`` (both
PROPOSED, centrally defined here rather than scattered).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Episode, StoryLedgerEntry

# PROPOSED: not derived from an existing standard. Centrally defined so a
# future tuning pass has one place to change, per the design doc's
# "no scattered magic numbers" requirement.
MAX_RETRIEVED_EVIDENCE_ITEMS = 3
MAX_EVIDENCE_TEXT_CHARS = 400


def _truncate(text: str, limit: int = MAX_EVIDENCE_TEXT_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _character_state_matches(
    context_json: dict[str, Any], entity_key_set: set[str]
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for item in context_json.get("character_states") or ():
        if not isinstance(item, dict):
            continue
        entity_key = item.get("entity_key")
        if entity_key not in entity_key_set:
            continue
        parts = [
            f"location: {item['location']}" if item.get("location") else None,
            f"emotional_state: {item['emotional_state']}" if item.get("emotional_state") else None,
            f"knowledge: {'; '.join(item['knowledge'])}" if item.get("knowledge") else None,
            f"held_props: {', '.join(item['held_props'])}" if item.get("held_props") else None,
        ]
        text = "; ".join(p for p in parts if p)
        if not text:
            continue
        matches.append(
            {
                "evidence_type": "CHARACTER_STATE",
                "entity_keys": (entity_key,),
                "text": text,
            }
        )
    return matches


def _relationship_state_matches(
    context_json: dict[str, Any], entity_key_set: set[str]
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for item in context_json.get("relationship_states") or ():
        if not isinstance(item, dict):
            continue
        entity_a, entity_b = item.get("entity_a"), item.get("entity_b")
        if entity_a not in entity_key_set and entity_b not in entity_key_set:
            continue
        parts = [
            f"closeness: {item['closeness']}" if item.get("closeness") else None,
            f"trust: {item['trust']}" if item.get("trust") else None,
            f"current_tension: {item['current_tension']}" if item.get("current_tension") else None,
            f"last_confirmed_change: {item['last_confirmed_change']}"
            if item.get("last_confirmed_change")
            else None,
        ]
        text = "; ".join(p for p in parts if p)
        if not text:
            continue
        matches.append(
            {
                "evidence_type": "RELATIONSHIP_STATE",
                "entity_keys": tuple(k for k in (entity_a, entity_b) if k),
                "text": text,
            }
        )
    return matches


def _prop_state_matches(
    context_json: dict[str, Any], entity_key_set: set[str]
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for item in context_json.get("prop_states") or ():
        if not isinstance(item, dict):
            continue
        owner, holder = item.get("owner_entity_key"), item.get("holder_entity_key")
        if owner not in entity_key_set and holder not in entity_key_set:
            continue
        parts = [
            f"prop: {item['prop_key']}" if item.get("prop_key") else None,
            f"location: {item['location']}" if item.get("location") else None,
            f"state: {item['established_state']}" if item.get("established_state") else None,
        ]
        text = "; ".join(p for p in parts if p)
        if not text:
            continue
        matches.append(
            {
                "evidence_type": "PROP_STATE",
                "entity_keys": tuple(k for k in (owner, holder) if k),
                "text": text,
            }
        )
    return matches


def resolve_relevant_older_evidence(
    session: Session,
    episode: Episode,
    *,
    entity_keys: tuple[str, ...],
    below_clip_index: int,
    max_items: int = MAX_RETRIEVED_EVIDENCE_ITEMS,
) -> tuple[dict[str, Any], ...]:
    """Bounded, deterministic retrieval of approved older evidence.

    Returns at most ``max_items`` records, each a JSON-serializable dict
    carrying full provenance, ordered by ``source_clip_index`` descending
    (most recent eligible evidence first) with the row's stable UUID as a
    deterministic tiebreak. Never queries outside ``episode.id`` -- Project/
    Episode isolation is structural, not a filter that can be forgotten.

    Returns an empty tuple immediately if ``entity_keys`` is empty: this
    retrieval is targeted, never a blanket history dump.
    """

    if not entity_keys or max_items <= 0:
        return ()

    entity_key_set = {key for key in entity_keys if key}
    if not entity_key_set:
        return ()

    rows = session.scalars(
        select(StoryLedgerEntry)
        .where(
            StoryLedgerEntry.episode_id == episode.id,
            StoryLedgerEntry.clip_index < below_clip_index,
        )
        .order_by(StoryLedgerEntry.clip_index.desc(), StoryLedgerEntry.id.asc())
    ).all()

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for row in rows:
        if len(results) >= max_items:
            break
        # PR-3B integration testing found the real shape candidate_approval.py
        # writes nests the four normalized ledgers under "normalized_ledgers"
        # (see candidate_approval.py's StoryLedgerEntry construction) --
        # PR-3A's original hand-built test fixtures used a flat shape that
        # never matched production data. Fixed here; PR-3A's own tests used
        # the same flat shape and needed no behavioral change, only this
        # corrected read path.
        normalized_ledgers = (row.context_json or {}).get("normalized_ledgers") or {}
        matches = (
            _character_state_matches(normalized_ledgers, entity_key_set)
            + _relationship_state_matches(normalized_ledgers, entity_key_set)
            + _prop_state_matches(normalized_ledgers, entity_key_set)
        )
        for match in matches:
            if len(results) >= max_items:
                break
            stable_evidence_id = f"story_ledger_entry:{row.id}:{match['evidence_type']}"
            if stable_evidence_id in seen_ids:
                continue
            seen_ids.add(stable_evidence_id)
            results.append(
                {
                    "stable_evidence_id": stable_evidence_id,
                    "episode_id": str(episode.id),
                    "source_clip_id": str(row.clip_id),
                    "source_clip_index": row.clip_index,
                    "approved_candidate_id": str(row.candidate_id),
                    "evidence_type": match["evidence_type"],
                    "entity_keys": tuple(match["entity_keys"]),
                    "source_text": _truncate(match["text"]),
                    "provenance": "story_ledger_entries",
                }
            )

    return tuple(results)


def resolve_related_entity_keys(story_memory: dict[str, Any]) -> tuple[str, ...]:
    """Deterministic entity-key extraction for the retrieval trigger.

    The only structural "this specific entity/topic still matters" signal
    in the current architecture is ``UnresolvedThread.related_entity_keys``
    (see ``story/schemas.py``). A thread with ``related_entity_keys is
    None`` preserves the legacy inclusive-projection rule for that thread
    (it does not name specific entities) and is deliberately excluded here
    -- PR-3A only fires retrieval for an explicit, named entity signal,
    never a guess.
    """

    threads = story_memory.get("unresolved_threads") or ()
    keys: list[str] = []
    seen: set[str] = set()
    for thread in threads:
        if not isinstance(thread, dict):
            continue
        related = thread.get("related_entity_keys")
        if not related:
            continue
        for key in related:
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
    return tuple(keys)
