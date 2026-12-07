"""LF2-R4T-F14-B — PlannerContextAdequacyContract.

Validates and projects the already-built planner payload/StoryPacket; it is
not a second Story authority model and never fabricates a value that has no
real authoritative source. Every category is classified along two axes:

- ``status``: PRESENT / MISSING / NOT_APPLICABLE (does the data exist).
- ``selection``: MANDATORY / RELEVANT_SELECTED / SUMMARY_ONLY / EXCLUDED
  (how much of it, if any, the planner payload actually carries).

and one authority axis:

- ``authority_level``: MANDATORY_PRODUCTION_AUTHORITY (missing blocks the LLM
  call before it is made), IMPORTANT_CREATIVE_CONTEXT (missing is reported,
  never blocking), OPTIONAL_ADVISORY_CONTEXT (missing is expected/normal).

Only a MANDATORY_PRODUCTION_AUTHORITY category with status MISSING blocks.
IMPORTANT_CREATIVE_CONTEXT / OPTIONAL_ADVISORY_CONTEXT categories being
MISSING (e.g. no CharacterStateLedger.knowledge evidence has ever been
produced by any real Candidate) are reported honestly as context gaps, never
promoted to a hard block and never fabricated with placeholder content.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict


class ContextCategoryStatus(StrEnum):
    PRESENT = "PRESENT"
    MISSING = "MISSING"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ContextSelectionTier(StrEnum):
    MANDATORY = "MANDATORY"
    RELEVANT_SELECTED = "RELEVANT_SELECTED"
    SUMMARY_ONLY = "SUMMARY_ONLY"
    EXCLUDED = "EXCLUDED"


class ContextAuthorityLevel(StrEnum):
    MANDATORY_PRODUCTION_AUTHORITY = "MANDATORY_PRODUCTION_AUTHORITY"
    IMPORTANT_CREATIVE_CONTEXT = "IMPORTANT_CREATIVE_CONTEXT"
    OPTIONAL_ADVISORY_CONTEXT = "OPTIONAL_ADVISORY_CONTEXT"


class ContextCategoryReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    category: str
    status: ContextCategoryStatus
    selection: ContextSelectionTier
    authority_level: ContextAuthorityLevel
    source: str
    content_hash: str
    reason: str
    candidate_item_count: int = 0
    selected_relevant_count: int = 0
    unscoped_backward_compatible_count: int = 0
    excluded_by_scope_count: int = 0
    missing_mandatory_scope_count: int = 0
    token_contribution: int = 0


class PlannerContextAdequacyContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    categories: tuple[ContextCategoryReport, ...] = ()

    @property
    def mandatory_missing(self) -> tuple[str, ...]:
        return tuple(
            item.category
            for item in self.categories
            if item.authority_level == ContextAuthorityLevel.MANDATORY_PRODUCTION_AUTHORITY
            and item.status == ContextCategoryStatus.MISSING
        )

    @property
    def is_blocking(self) -> bool:
        return bool(self.mandatory_missing)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def _hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _report(
    category: str,
    *,
    present: bool,
    not_applicable: bool = False,
    selection: ContextSelectionTier,
    authority_level: ContextAuthorityLevel,
    source: str,
    reason: str,
    value: Any = None,
    selection_metrics: dict[str, int] | None = None,
) -> ContextCategoryReport:
    status = (
        ContextCategoryStatus.NOT_APPLICABLE
        if not_applicable
        else (ContextCategoryStatus.PRESENT if present else ContextCategoryStatus.MISSING)
    )
    return ContextCategoryReport(
        category=category,
        status=status,
        selection=selection if status == ContextCategoryStatus.PRESENT else ContextSelectionTier.EXCLUDED,
        authority_level=authority_level,
        source=source,
        content_hash=_hash(value) if value is not None else _hash(status.value),
        reason=reason,
        **dict(selection_metrics or {}),
    )


def evaluate_context_adequacy(packet: Any, payload: dict[str, Any]) -> PlannerContextAdequacyContract:
    """Build the PlannerContextAdequacyContract for one planner request.

    ``packet`` is the already-constructed ``StoryPacket``; ``payload`` is the
    already-built ``build_planner_input_payload`` dict. This function reads,
    it does not construct anything -- every category is a projection of data
    already produced upstream by ``story/packet.py``.
    """

    mandatory = ContextAuthorityLevel.MANDATORY_PRODUCTION_AUTHORITY
    important = ContextAuthorityLevel.IMPORTANT_CREATIVE_CONTEXT
    optional = ContextAuthorityLevel.OPTIONAL_ADVISORY_CONTEXT
    selected = ContextSelectionTier.RELEVANT_SELECTED
    mandatory_tier = ContextSelectionTier.MANDATORY
    summary_tier = ContextSelectionTier.SUMMARY_ONLY

    current_act = payload.get("current_act") or {}
    current_scene = payload.get("current_scene") or {}
    current_beat = payload.get("current_beat") or {}
    beat_execution = payload.get("beat_execution") or {}
    canonical_reality = payload.get("canonical_reality") or {}
    creative_authority = payload.get("creative_authority") or {}
    characters = (creative_authority.get("characters_relationships_world") or {}).get("characters") or {}
    relationships = (creative_authority.get("characters_relationships_world") or {}).get("relationships") or []
    production_authority = payload.get("production_authority") or {}
    environment = payload.get("environment") or {}

    is_first_clip = bool(int(packet.clip_index) <= 1)

    categories = (
        _report(
            "episode_identity",
            present=bool(payload.get("scope", {}).get("episode_title")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="StoryPacket.episode_title",
            reason="Episode identity is required to make any dramatic decision.",
            value=payload.get("scope"),
        ),
        _report(
            "act",
            present=bool(current_act),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="StoryPacket.current_act",
            reason="Act framing is required production authority.",
            value=current_act,
        ),
        _report(
            "scene",
            present=bool(current_scene),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="StoryPacket.current_scene",
            reason="Scene framing is required production authority.",
            value=current_scene,
        ),
        _report(
            "beat",
            present=bool(current_beat),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="StoryPacket.current_beat",
            reason="Beat framing is required production authority.",
            value=current_beat,
        ),
        _report(
            "scheduled_dramatic_unit",
            present=bool(beat_execution.get("current_scheduled_unit")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="beat_execution_plan.current_scheduled_unit",
            reason="The scheduled unit tells the planner what this Clip must realize.",
            value=beat_execution.get("current_scheduled_unit"),
        ),
        _report(
            "scheduled_event_authority",
            present=bool(beat_execution.get("allowed_events_this_clip")),
            not_applicable=not bool(beat_execution.get("required_event_records")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="beat_execution_plan.allowed_events_this_clip",
            reason=(
                "No required events remain for this Beat; NOT_APPLICABLE is correct."
                if not bool(beat_execution.get("required_event_records"))
                else "Allowed-event authority bounds which events the LLM may realize."
            ),
            value=beat_execution.get("allowed_events_this_clip"),
        ),
        _report(
            "reserved_future_events",
            present=bool(beat_execution.get("reserved_events_for_future_clips")),
            not_applicable=not bool(beat_execution.get("required_event_records")),
            selection=selected,
            authority_level=important,
            source="beat_execution_plan.reserved_events_for_future_clips",
            reason="Reserved events prevent the planner from front-loading future Beats.",
            value=beat_execution.get("reserved_events_for_future_clips"),
        ),
        _report(
            "beat_exit_authority",
            present=bool(current_beat.get("exit_condition")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="current_beat.exit_condition",
            reason="Beat EXIT is backend-owned and requires an explicit exit condition to advise against.",
            value=current_beat.get("exit_condition"),
        ),
        _report(
            "previous_approved_actual_ending",
            present=bool(canonical_reality.get("previous_approved_actual_ending")),
            not_applicable=is_first_clip,
            selection=mandatory_tier,
            authority_level=mandatory,
            source="canonical_reality.previous_approved_actual_ending",
            reason=(
                "Clip 1 (START) has no previous approved ending; NOT_APPLICABLE is correct."
                if is_first_clip
                else "Continuation Clips must anchor to the last human-approved rendered reality."
            ),
            value=canonical_reality.get("previous_approved_actual_ending"),
        ),
        _report(
            "temporal_authority",
            present=bool(environment.get("current_temporal_state")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="environment.current_temporal_state",
            reason="Time-of-day/lighting/location continuity is deterministic backend authority.",
            value=environment.get("current_temporal_state"),
        ),
        _report(
            "relevant_character_context",
            present=bool(characters),
            selection=selected,
            authority_level=important,
            source="creative_authority.characters_relationships_world.characters",
            reason=(
                "Relevance-filtered per F14-B (present speakers + scene participants + "
                "authored-dialogue speakers + relationship partners of any of those)."
                if characters
                else "No character reached relevance selection for this Clip."
            ),
            value=characters,
        ),
        _report(
            "relevant_relationship_context",
            present=bool(relationships),
            not_applicable=len(characters) < 2,
            selection=selected,
            authority_level=important,
            source="creative_authority.characters_relationships_world.relationships",
            reason=(
                "Fewer than two relevant characters; no relationship context applies."
                if len(characters) < 2
                else (
                    "Relevance-selected per F14-B (touches at least one present character), "
                    "not the previous positional first-4 cap."
                    if relationships
                    else "No authored relationship touches a currently relevant character."
                )
            ),
            value=relationships,
        ),
        _report(
            "character_knowledge_state",
            present=any(
                isinstance(item, dict) and item.get("known_facts")
                for item in characters.values()
            ),
            selection=selected,
            authority_level=important,
            source="characters.*.known_facts/unknown_facts/secrets (AUTHORED_CHARACTER_KNOWLEDGE_BASELINE)",
            reason=(
                "Only the static authored baseline is available; CANONICAL_CURRENT_KNOWLEDGE "
                "(CharacterStateLedger.knowledge) exists as a schema field but no real Candidate "
                "in this codebase has ever populated it -- reported as a genuine gap, not fabricated."
            ),
            value=[item.get("known_facts") for item in characters.values() if isinstance(item, dict)],
        ),
        _report(
            "relevant_props",
            present=False,
            not_applicable=True,
            selection=summary_tier,
            authority_level=optional,
            source="story_state_ledgers.prop_states",
            reason=(
                "Prop ledgers exist in the schema (PropStateLedger) but are not yet projected "
                "into the planner payload; NOT_APPLICABLE until a real production case populates them."
            ),
        ),
        _report(
            "recent_approved_continuity",
            present=bool(canonical_reality.get("recent_approved_clips")),
            not_applicable=is_first_clip,
            selection=selected,
            authority_level=important,
            source="canonical_reality.recent_approved_clips",
            reason="Bounded to the last 5 approved Clips (existing bound, unchanged in F14-B).",
            value=canonical_reality.get("recent_approved_clips"),
        ),
        _report(
            "recent_approved_dialogue",
            present=any(
                (item.get("clip_spec") or {}).get("dialogue_turns")
                for item in (canonical_reality.get("recent_approved_clips") or [])
                if isinstance(item, dict)
            ),
            not_applicable=is_first_clip,
            selection=selected,
            authority_level=important,
            source="canonical_reality.recent_approved_clips[*].clip_spec.dialogue_turns",
            reason="Carried within the same bounded recent-clips window; not a separate transcript.",
        ),
        _report(
            "do_not_repeat_context",
            present=bool(beat_execution.get("do_not_repeat_unit_ids")),
            not_applicable=not bool(beat_execution.get("remaining_scheduled_units")),
            selection=selected,
            authority_level=important,
            source="beat_execution_plan.do_not_repeat_unit_ids",
            reason="Prevents the planner from re-proposing an already-completed scheduled unit.",
            value=beat_execution.get("do_not_repeat_unit_ids"),
        ),
        _report(
            "speech_production_envelope",
            present=bool(payload.get("speech_production_envelope")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="StoryPacket.speech_production_envelope",
            reason="Deterministic word/duration budget; required to bound dialogue before generation.",
            value=payload.get("speech_production_envelope"),
        ),
        _report(
            "effective_clip_duration",
            present=bool(production_authority.get("pacing", {}).get("accepted_effective_runtime_sec") is not None)
            or bool(payload.get("speech_production_envelope", {}).get("effective_new_footage_sec")),
            selection=mandatory_tier,
            authority_level=mandatory,
            source="speech_production_envelope.effective_new_footage_sec",
            reason="The real per-Clip footage seconds this Clip will actually render.",
            value=payload.get("speech_production_envelope", {}).get("effective_new_footage_sec"),
        ),
    )
    all_categories: tuple[ContextCategoryReport, ...] = categories + _memory_categories(packet, payload)
    return PlannerContextAdequacyContract(categories=all_categories)


def _memory_categories(packet: Any, payload: dict[str, Any]) -> tuple[ContextCategoryReport, ...]:
    """LF2-R4T-F14-B3-3: observability only, per the explicit authorization
    -- none of these are MANDATORY_PRODUCTION_AUTHORITY. A Clip may
    legitimately have no relationship change/promise/dialogue/thread; that
    absence is never invalid."""
    important = ContextAuthorityLevel.IMPORTANT_CREATIVE_CONTEXT
    selected = ContextSelectionTier.RELEVANT_SELECTED
    creative_authority = payload.get("creative_authority") or {}
    characters = (creative_authority.get("characters_relationships_world") or {}).get("characters") or {}
    relationships = (creative_authority.get("characters_relationships_world") or {}).get("relationships") or []
    durable_memory = (payload.get("canonical_reality") or {}).get("durable_memory") or {}
    # Reuse story.packet's one selection authority. The returned manifest is
    # evidence only and never becomes part of the model-facing payload.
    from h3_studio.story.packet import _relevant_character_keys, build_durable_memory_selection

    relevant_keys_cf = {key.casefold() for key in _relevant_character_keys(packet)}
    _projection, selection_manifest = build_durable_memory_selection(
        packet.story_memory or {},
        relevant_keys_cf,
    )

    has_character_knowledge = any(
        isinstance(item, dict) and item.get("canonical_current_state", {}).get("knowledge")
        for item in characters.values()
    )
    has_relationship_state = any(
        isinstance(item, dict) and item.get("canonical_current_state")
        for item in relationships
    )
    return (
        _report(
            "canonical_character_knowledge",
            present=has_character_knowledge,
            selection=selected,
            authority_level=important,
            source="creative_authority.characters[*].canonical_current_state.knowledge",
            reason=(
                "Relevance-selected Characters have confirmed current epistemic state."
                if has_character_knowledge
                else "No relevance-selected Character has confirmed current knowledge for this Clip -- normal for silent/action Clips."
            ),
            value=[item.get("canonical_current_state", {}).get("knowledge") for item in characters.values()],
        ),
        _report(
            "canonical_relationship_state",
            present=has_relationship_state,
            not_applicable=len(characters) < 2,
            selection=selected,
            authority_level=important,
            source="creative_authority.relationships[*].canonical_current_state",
            reason=(
                "Fewer than two relevant characters; no relationship state applies."
                if len(characters) < 2
                else (
                    "A relevance-selected relationship pair has confirmed current state."
                    if has_relationship_state
                    else "No relevance-selected relationship pair has confirmed current state for this Clip."
                )
            ),
            value=[item.get("canonical_current_state") for item in relationships],
        ),
        _report(
            "relevant_world_facts",
            present=bool(durable_memory.get("world_facts")),
            selection=selected,
            authority_level=important,
            source="canonical_reality.durable_memory.world_facts",
            reason=(
                "Reviewer-confirmed entity scope selected this Clip's world facts; "
                "legacy unscoped facts remain backward-compatibly included."
                if durable_memory.get("world_facts")
                else "No scoped or legacy world fact is relevant to this Clip."
            ),
            value=durable_memory.get("world_facts"),
            selection_metrics=selection_manifest["world_facts"],
        ),
        _report(
            "open_promises",
            present=bool(durable_memory.get("open_promises")),
            selection=selected,
            authority_level=important,
            source="canonical_reality.durable_memory.open_promises",
            reason=(
                "Relevance-selected by speaker/target against this Clip's present entities."
                if durable_memory.get("open_promises")
                else "No open promise involves a relevance-selected entity for this Clip."
            ),
            value=durable_memory.get("open_promises"),
            selection_metrics=selection_manifest["open_promises"],
        ),
        _report(
            "open_callbacks",
            present=bool(durable_memory.get("open_callbacks")),
            selection=selected,
            authority_level=important,
            source="canonical_reality.durable_memory.open_callbacks",
            reason=(
                "Reviewer-confirmed entity scope selected this Clip's callbacks; "
                "legacy unscoped callbacks remain backward-compatibly included."
                if durable_memory.get("open_callbacks")
                else "No scoped or legacy callback is relevant to this Clip."
            ),
            value=durable_memory.get("open_callbacks"),
            selection_metrics=selection_manifest["open_callbacks"],
        ),
        _report(
            "open_unresolved_threads",
            present=bool(durable_memory.get("unresolved_threads")),
            selection=selected,
            authority_level=important,
            source="canonical_reality.durable_memory.unresolved_threads",
            reason=(
                "Reviewer-confirmed entity scope selected this Clip's threads; "
                "legacy unscoped threads remain backward-compatibly included."
                if durable_memory.get("unresolved_threads")
                else "No scoped or legacy unresolved thread is relevant to this Clip."
            ),
            value=durable_memory.get("unresolved_threads"),
            selection_metrics=selection_manifest["unresolved_threads"],
        ),
    )
