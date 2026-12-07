"""Bounded authoritative context passed to the Local LLM planner."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import object_session

from h3_studio.db.models import (
    DialogueLine,
    Episode,
    EpisodePromptSetting,
    PromptCharacter,
    ReferenceBinding,
    StoryLedgerEntry,
)
from h3_studio.production.quality_contracts import build_speech_production_envelope
from h3_studio.production.reference_authority import (
    ReferenceAuthorityError,
    production_speaker_bindings,
    resolve_effective_reference_preset,
)
from h3_studio.story.authority import ClipPlanningEnvelope, StoryAuthoritySnapshot
from h3_studio.story.authority_service import StoryExecutionAuthority
from h3_studio.story.historical_evidence import (
    resolve_related_entity_keys,
    resolve_relevant_older_evidence,
)
from h3_studio.story.memory_updates import relationship_pair_key
from h3_studio.story.pacing_authority import (
    SCHEMA_VERSION as PACING_SCHEMA_VERSION,
)
from h3_studio.story.progress import (
    resolve_story_position_for_next_clip,
    resolve_story_progress,
)
from h3_studio.story.runtime_budget import EpisodeRuntimeAllocator
from h3_studio.story.schemas import CreativeDirectorContext
from h3_studio.story.speech_authority import resolve_packet_speech_authority
from h3_studio.story.structured_events import normalize_beat_events
from h3_studio.story.temporal import (
    future_lighting_arc,
    project_current_temporal_authority,
    resolve_scene_transition_authority_with_provenance,
)


def _authority_manifest(sections: dict[str, Any]) -> dict[str, Any]:
    """Describe exactly which bounded authority sections reached the planner."""
    result: dict[str, Any] = {}
    for name, value in sections.items():
        encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, default=str).encode()
        result[name] = {
            "status": "SELECTED" if value not in (None, {}, [], ()) else "EMPTY",
            "selection_reason": "CURRENT_PRODUCTION_AUTHORITY",
            "source": name.upper(),
            "source_id": (
                value.get("id")
                if isinstance(value, dict) and value.get("id") is not None
                else None
            ),
            "source_revision": "CURRENT",
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "byte_size": len(encoded),
            "estimated_tokens": max(1, len(encoded) // 4) if value not in (None, {}, [], ()) else 0,
        }
    return result


def build_planner_input_payload(
    packet: Any,
    *,
    creative_direction: str = "",
) -> dict[str, Any]:
    """Return the bounded, stable-prefix payload sent to the Local LLM.

    ``StoryPacket`` remains the complete immutable planning evidence.  The
    provider payload is deliberately a compact projection: it keeps every
    authority required to make one ClipSpec, but removes duplicate copies of
    episode memory and unbounded accepted history.  Stable key order and one
    JSON representation improve llama.cpp slot/KV prefix reuse between clips.
    """

    current_beat = _compact_current_beat(packet.current_beat or {})
    beat_plan = _compact_beat_plan(packet.beat_execution_plan or packet.beat_progress or {})
    envelope = _compact_envelope(packet.clip_planning_envelope or {})
    recent = [_compact_accepted_clip(item) for item in packet.recent_accepted_clips[-5:]]
    relevant_character_keys = _relevant_character_keys(packet)
    authority = _compact_creative_authority(
        packet.creative_director_context.model_dump(mode="json"),
        relevant_keys=relevant_character_keys,
        current_state_ledgers=packet.story_state_ledgers or {},
        story_memory=packet.story_memory or {},
    )
    relevant_keys_cf = {str(item).casefold() for item in relevant_character_keys}
    durable_memory, _durable_memory_selection = build_durable_memory_selection(
        packet.story_memory or {},
        relevant_keys_cf,
    )
    episode_bible = _compact_episode_bible(packet.episode_bible or {}, packet.episode)
    previous_ending = _compact_previous_ending(packet.previous_actual_ending_state or {})
    current_act = _compact_position(packet.current_act or {})
    current_scene = _compact_position(packet.current_scene or {})
    return {
        "contract": "PlannerInputContract.r4t-f8",
        "scope": {
            "episode_title": packet.episode_title,
            "clip_index": packet.clip_index,
            "workflow_role": packet.workflow_role,
        },
        "current_act": current_act,
        "current_scene": current_scene,
        "current_beat": current_beat,
        "operator_creative_direction": creative_direction.strip(),
        "episode_authority": {
            "title": packet.episode_title,
            "target_runtime_sec": packet.episode.get("target_runtime_sec"),
            "bible": episode_bible,
            "global_art_direction_advisory": _compact_text(packet.episode.get("visual_style"), 900),
            "art_direction_is_not_temporal_execution": True,
        },
        "beat_execution": {
            # LF2-R4T-F14-B: the "plan" sub-dict previously duplicated below
            # was verified byte-identical to these flattened fields (F14-A
            # acceptance report Sec. 15-16, ~870 tokens, no downstream
            # backend consumer reads payload["beat_execution"]["plan"] --
            # only these flattened field names, which are also what
            # CLIP_SPEC_SYSTEM_PROMPT and test_lf2_r4t_f6_contracts.py
            # reference by name). Kept: the single canonical representation.
            "min_clip_budget": beat_plan.get("min_clip_budget"),
            "target_clip_budget": beat_plan.get("target_clip_budget"),
            "max_clip_budget": beat_plan.get("max_clip_budget"),
            "accepted_clip_count": beat_plan.get("accepted_clip_count", 0),
            "required_event_ids_satisfied": beat_plan.get(
                "required_event_ids_satisfied", []
            ),
            "required_event_ids_remaining": beat_plan.get(
                "required_event_ids_remaining", []
            ),
            "allowed_events_this_clip": beat_plan.get("allowed_events_this_clip", []),
            "reserved_events_for_future_clips": beat_plan.get(
                "reserved_events_for_future_clips", []
            ),
            "required_events_remaining": beat_plan.get("required_events_remaining", []),
            "exit_condition": current_beat.get("exit_condition"),
            "exit_eligible": beat_plan.get("exit_eligible", False),
            "dramatic_unit": beat_plan.get("dramatic_unit", ""),
            "bridge_allowed": beat_plan.get("bridge_allowed", False),
            "exit_intent": beat_plan.get("exit_intent", ""),
            "schedule_version": beat_plan.get("schedule_version", ""),
            "current_scheduled_unit": beat_plan.get("current_scheduled_unit", {}),
            "remaining_scheduled_units": beat_plan.get("remaining_scheduled_units", []),
            "recently_completed_unit_ids": beat_plan.get("recently_completed_unit_ids", []),
            "do_not_repeat_unit_ids": beat_plan.get("do_not_repeat_unit_ids", []),
            "required_event_records": list(normalize_beat_events(current_beat.get("required_events", []))),
        },
        "canonical_reality": {
            # LF2-R4T-F14-B3-3: replaces the previous unfiltered, unlabeled
            # full StoryMemory dump. Character knowledge / relationship
            # current-state now live in creative_authority (alongside their
            # authored baseline, per the explicit "preserve both concepts
            # distinctly, in one place" requirement) -- durable_memory
            # carries only the categories with no other home: world facts,
            # open promises/callbacks/threads, each explicitly authority-
            # labeled APPROVED_CANONICAL_CURRENT_STATE (never AUTHORED/
            # PLANNED). See story/packet.py::_compact_durable_memory.
            "durable_memory": durable_memory,
            "recent_approved_clips": recent,
            # PR-3A: bounded, deterministic excerpts from Clips older than
            # the recent window, targeted at entities an UnresolvedThread
            # explicitly names. Additive historical detail only -- never
            # authoritative over durable_memory/approved_story_state_ledgers
            # above, which already reflect current confirmed state.
            "older_approved_evidence": list(getattr(packet, "older_approved_evidence", ())),
            "previous_approved_actual_ending": previous_ending,
            # F9 Section 17: normalized Character/Relationship/Prop/
            # SceneTemporal state from the most recently approved Clip's
            # StoryLedgerEntry — human-confirmed evidence only. LF2-R4T-
            # F14-B3-3: knowledge/relationship-current-state fields are
            # stripped here (confirmed duplicated with creative_authority's
            # canonical_current_state, see acceptance report sec. 15) --
            # this section keeps only its own unique physical/spatial/prop
            # fields.
            "approved_story_state_ledgers": _compact_story_state_ledgers_for_planner(
                packet.story_state_ledgers or {}
            ),
        },
        "environment": {
            "current_temporal_state": dict(packet.current_temporal_authority or {}),
            "future_lighting_advisory": _compact_text(
                (packet.future_lighting_arc or {}).get("text"), 500
            ),
            "future_arc_is_advisory_only": True,
            "temporal_transition_authorized": bool(
                envelope.get("temporal_transition_authorized", False)
            ),
        },
        "creative_authority": {
            "characters_relationships_world": {
                key: authority.get(key, {})
                for key in ("characters", "relationships", "world")
                # LF2-R4T-F14-B3-4: canonical_current_state_authority is a
                # single section-level authority declaration (see
                # _compact_creative_authority), included alongside the
                # picked keys only when present rather than defaulting to {}.
            } | (
                {"canonical_current_state_authority": authority["canonical_current_state_authority"]}
                if "canonical_current_state_authority" in authority
                else {}
            ),
            "directing_audio_language": {
                key: authority.get(key, {}) for key in ("directing", "audio")
            },
        },
        "current_clip_intent": {
            "entry_state": _compact_entry_state(packet.entry_state or {}),
            "required_change": _compact_text(packet.required_change, 800),
            "exit_state": _compact_entry_state(packet.exit_state or {}),
            "dialogue_feasibility": {
                "available_speech_seconds": (packet.speech_production_envelope or {}).get("available_speech_sec", 3.6),
                "max_dialogue_words": (packet.speech_production_envelope or {}).get("max_dialogue_words", 9),
                "recommended_dialogue_words": (packet.speech_production_envelope or {}).get("recommended_total_words", 8),
                "instruction": (
                    "This single clip can physically fit at most "
                    f"{(packet.speech_production_envelope or {}).get('available_speech_sec', 3.6):.1f}s of speech "
                    f"(maximum {(packet.speech_production_envelope or {}).get('max_dialogue_words', 9)} words). "
                    "Write only the current slice of dialogue. Defer remaining Beat dialogue to subsequent clips."
                ),
            },
        },
        "speech_production_envelope": dict(packet.speech_production_envelope or {}),
        "production_authority": {
            "constraints": _compact_constraints(packet.production_constraints or {}),
            "valid_speakers": list(packet.valid_speakers),
            "reference_preset": packet.reference_preset_summary,
            "speech_requirement": dict(packet.speech_requirement or {}),
            "pacing": _compact_pacing(packet.pacing or {}),
            "runtime_target_sec": packet.episode.get("target_runtime_sec"),
            "planning_envelope": envelope,
            "speech_production_envelope": dict(packet.speech_production_envelope or {}),
            "authored_dialogue_lines": [
                _compact_dialogue_line(item)
                for item in getattr(packet, "authored_dialogue_lines", ())
            ],
        },
        "reference_authority": {
            "valid_speakers": list(packet.valid_speakers),
            "reference_preset": packet.reference_preset_summary,
            "speaker_bindings_are_backend_owned": True,
        },
        "authority_manifest": {
            "source_revision": "CURRENT",
            "backend_owned": True,
            "full_packet_manifest_hash": hashlib.sha256(
                json.dumps(packet.authority_manifest or {}, sort_keys=True, default=str).encode()
            ).hexdigest(),
        },
        # Deliberately duplicated as a compact, named priority block in the
        # dynamic suffix.  The stable authority prefix remains cacheable;
        # this gives the model an unambiguous last-mile task summary without
        # allowing history or future Beat data to masquerade as the current
        # objective.
        "immediate_task": {
            "current_beat_objective": _compact_text(
                current_beat.get("objective") or packet.required_change, 800
            ),
            "remaining_required_events": beat_plan.get("required_events_remaining", []),
            "current_clip_required_change": _compact_text(packet.required_change, 800),
            "previous_approved_actual_ending": previous_ending,
            "active_dialogue_obligation": [
                _compact_dialogue_line(item)
                for item in getattr(packet, "authored_dialogue_lines", ())
                if isinstance(item, dict)
            ],
            "active_participants": list(packet.valid_speakers),
            "relevant_story_memory": {
                "characters_relationships": authority.get("characters", {}),
                "durable_memory": durable_memory,
            },
            "relationship_emotional_state": {
                "relationships": authority.get("relationships", []),
                "current_beat": current_beat,
            },
            "instruction": (
                "Plan only this immediate Clip. Do not consume reserved future events "
                "or treat future lighting/history as current authority."
            ),
        },
        "clip_planning_envelope": envelope,
        "output_rules": {
            "purpose_is_dramatic_only": True,
            "story_identity_is_backend_owned": True,
            "references_speakers_workflow_and_latent_are_backend_owned": True,
            "output_schema": "LLMClipProposal",
            "backend_compiles_bindings_and_execution_authority": True,
        },
        **({"creative_direction_override": creative_direction} if creative_direction else {}),
    }


def _compact_text(value: object, limit: int = 600) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _speaker_key_identity_map(packet: Any) -> dict[str, str]:
    """Resolve this Clip's locked speaker_bindings (production_constraints,
    already present on every packet via production_speaker_bindings()) into
    a casefolded-raw -> canonical Character/Entity identity map.

    LF2-R4T-F14-B2: ``valid_speakers``/``SpeakerBinding.speaker_key`` are the
    Speaker.key voice/reference-ROUTING namespace (e.g. "s1"/"s2" in real
    production) -- a different backend identity space than Entity.key
    ("luca"/"alberto") the Creative Bible is authored under. Reuses the
    SAME persisted binding data _authority_bindings/production_speaker_
    bindings already attach to the packet; introduces no new authority.
    """
    from h3_studio.production.speaker_binding import SpeakerBinding, build_identity_resolution_map

    raw_bindings = (packet.production_constraints or {}).get("speaker_bindings")
    if not isinstance(raw_bindings, list):
        return {}
    bindings: list[SpeakerBinding] = []
    for item in raw_bindings:
        if isinstance(item, dict):
            try:
                bindings.append(SpeakerBinding.model_validate(item))
            except Exception:
                continue
    by_raw, _ = build_identity_resolution_map(bindings)
    return by_raw


def _relevant_character_keys(packet: Any) -> set[str]:
    """LF2-R4T-F14-B relevance set: present-this-Clip entities only.

    Present = valid_speakers (backend reference authority for this Clip,
    resolved through this Clip's own locked bindings to canonical Character/
    Entity identity -- see ``_speaker_key_identity_map``) + the current
    Scene's authored participant roster + the speaker of any authored
    dialogue line attached to the current Beat. This is real, already-
    authoritative data -- no new inference/model is introduced. Matching
    against the Creative Bible's character keys is case-insensitive (see
    ``_compact_creative_authority``) since the Bible's authored key casing
    and the backend Entity.key casing are not guaranteed to agree.
    """
    identity_map = _speaker_key_identity_map(packet)
    present: set[str] = set()
    for item in packet.valid_speakers or ():
        raw = str(item)
        present.add(identity_map.get(raw.strip().casefold(), raw))
    current_scene = packet.current_scene or {}
    for item in current_scene.get("participants", []) or []:
        present.add(str(item))
    for line in packet.authored_dialogue_lines or ():
        speaker = line.get("speaker_key") if isinstance(line, dict) else None
        if speaker:
            raw = str(speaker)
            present.add(identity_map.get(raw.strip().casefold(), raw))
    return present


def _memory_item_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump(mode="json")
        return dumped if isinstance(dumped, dict) else None
    return None


def _related_scope(item: dict[str, Any]) -> set[str] | None:
    raw = item.get("related_entity_keys")
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)):
        return set()
    return {str(key).casefold() for key in raw if str(key).strip()}


def _selection_summary(
    *,
    candidates: list[dict[str, Any]],
    selected: list[dict[str, Any]],
    unscoped_count: int,
) -> dict[str, int]:
    encoded = json.dumps(selected, ensure_ascii=True, sort_keys=True, default=str).encode()
    return {
        "candidate_item_count": len(candidates),
        "selected_relevant_count": len(selected),
        "unscoped_backward_compatible_count": unscoped_count,
        "excluded_by_scope_count": len(candidates) - len(selected),
        "missing_mandatory_scope_count": 0,
        "token_contribution": max(1, len(encoded) // 4) if selected else 0,
    }


def build_durable_memory_selection(
    story_memory: dict[str, Any], relevant_keys_cf: set[str]
) -> tuple[dict[str, Any], dict[str, dict[str, int]]]:
    """Build the LLM-visible durable-memory view plus non-LLM evidence.

    World facts, callbacks, and threads may now carry a reviewer-confirmed
    ``related_entity_keys`` scope. Scoped entries are selected only when
    their stable canonical Entity.key intersects the Clip's existing F14-B
    relevance set. Scope absent means historical/unscoped and deliberately
    preserves the old inclusive behavior. The selection manifest is returned
    separately so it can feed ContextAdequacy evidence without leaking
    debugging policy metadata into the model-facing prompt.
    """
    established_facts = [
        item for raw in story_memory.get("established_facts") or ()
        if (item := _memory_item_dict(raw)) is not None
    ]
    promises = [
        item for raw in story_memory.get("promises_and_commitments") or ()
        if (item := _memory_item_dict(raw)) is not None
    ]
    callbacks = [
        item for raw in story_memory.get("callbacks") or ()
        if (item := _memory_item_dict(raw)) is not None
    ]
    threads = [
        item for raw in story_memory.get("unresolved_threads") or ()
        if (item := _memory_item_dict(raw)) is not None
    ]

    def scoped_items(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        selected_items: list[dict[str, Any]] = []
        unscoped = 0
        for item in items:
            scope = _related_scope(item)
            if scope is None:
                unscoped += 1
                selected_items.append(item)
            elif scope & relevant_keys_cf:
                selected_items.append(item)
        return selected_items, unscoped

    selected_facts, unscoped_facts = scoped_items(established_facts)
    selected_callbacks, unscoped_callbacks = scoped_items(callbacks)
    selected_threads, unscoped_threads = scoped_items(threads)
    selected_promises = [
        item
        for item in promises
        if (
            not relevant_keys_cf
            or str(item.get("speaker", "")).casefold() in relevant_keys_cf
            or str(item.get("target", "")).casefold() in relevant_keys_cf
        )
    ]

    world_facts = [{"fact_summary": item.get("fact_summary")} for item in selected_facts]
    open_promises = [
        {"speaker": item.get("speaker"), "target": item.get("target"), "content": item.get("content")}
        for item in selected_promises
    ]
    open_callbacks = [{"setup_summary": item.get("setup_summary")} for item in selected_callbacks]
    open_threads = [
        {
            "summary": item.get("summary"), "status": item.get("status"),
            "current_state": item.get("current_state"), "priority": item.get("priority"),
        }
        for item in selected_threads
    ]
    projection: dict[str, Any] = {
        "world_facts": world_facts,
        "open_promises": open_promises,
        "open_callbacks": open_callbacks,
        "unresolved_threads": open_threads,
    }
    if any((world_facts, open_promises, open_callbacks, open_threads)):
        projection["authority"] = "APPROVED_CANONICAL_CURRENT_STATE"
    manifest = {
        "world_facts": _selection_summary(
            candidates=established_facts,
            selected=world_facts,
            unscoped_count=unscoped_facts,
        ),
        "open_promises": _selection_summary(
            candidates=promises,
            selected=open_promises,
            unscoped_count=0,
        ),
        "open_callbacks": _selection_summary(
            candidates=callbacks,
            selected=open_callbacks,
            unscoped_count=unscoped_callbacks,
        ),
        "unresolved_threads": _selection_summary(
            candidates=threads,
            selected=open_threads,
            unscoped_count=unscoped_threads,
        ),
    }
    return projection, manifest


def _compact_durable_memory(story_memory: dict[str, Any], relevant_keys_cf: set[str]) -> dict[str, Any]:
    """Compatibility wrapper for existing callers/tests of the old helper."""
    projection, _manifest = build_durable_memory_selection(story_memory, relevant_keys_cf)
    return projection


_STORY_STATE_LEDGER_DUPLICATED_RELATIONSHIP_FIELDS = frozenset((
    "closeness", "emotional_distance", "trust", "current_tension", "unspoken_issue", "current_bid",
))


def _compact_story_state_ledgers_for_planner(ledgers: dict[str, Any]) -> dict[str, Any]:
    """LF2-R4T-F14-B3-3: strip the fields now sourced exclusively from
    StoryMemory (via creative_authority.*.canonical_current_state) to
    remove the confirmed BYTE_TEXT_DUPLICATION (F14-B3-3 acceptance report
    sec. 15) -- keeps this section's own unique physical/spatial/prop/
    scene fields unchanged."""
    result = dict(ledgers)
    character_states = result.get("character_states")
    if isinstance(character_states, list):
        result["character_states"] = [
            {key: value for key, value in item.items() if key != "knowledge"}
            if isinstance(item, dict) else item
            for item in character_states
        ]
    relationship_states = result.get("relationship_states")
    if isinstance(relationship_states, list):
        result["relationship_states"] = [
            {
                key: value for key, value in item.items()
                if key not in _STORY_STATE_LEDGER_DUPLICATED_RELATIONSHIP_FIELDS
            }
            if isinstance(item, dict) else item
            for item in relationship_states
        ]
    return result


def _compact_creative_authority(
    value: dict[str, Any],
    *,
    relevant_keys: set[str] | None = None,
    current_state_ledgers: dict[str, Any] | None = None,
    story_memory: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Keep only clip-relevant creative guidance in the stable prefix.

    LF2-R4T-F14-B: characters/relationships are now relevance-filtered
    instead of (characters) unfiltered-full-roster / (relationships)
    positionally capped to the first 4. ``relevant_keys`` is the
    present-this-Clip set (see ``_relevant_character_keys``); it is expanded
    below to include any character connected to a present character by an
    authored RelationshipDynamic edge (e.g. an offscreen character discussed
    in dialogue with a present one), matching the F14-B "CONTEXT_RELEVANT_
    ENTITY" requirement without inventing free-text mention detection.
    """
    character_fields = (
        "core_desire", "immediate_want", "fear", "emotional_baseline",
        "speech_style", "vocabulary_style", "speech_rhythm", "humor_style",
        "physical_acting_habits", "gesture_tendencies", "conflict_behavior",
        "vulnerability_behavior", "forbidden_behavior", "known_facts",
        "unknown_facts", "secrets", "assumptions", "current_arc_stage",
    )
    directing_fields = (
        "visual_grammar", "camera_grammar", "camera_movement_style",
        "framing_priorities", "reaction_shot_philosophy", "performance_emphasis",
        "staging_philosophy", "editing_rhythm", "silence_policy",
    )
    audio_fields = (
        "dialogue_priority", "ambience_philosophy", "environmental_sound_language",
        "silence_usage", "music_policy", "emotional_audio_arc",
    )
    world_fields = (
        "physical_rules", "world_rules", "location_identity", "weather_constraints",
        "environment_continuity", "forbidden_setting_drift",
    )
    # LF2-R4T-F14-B2: the Creative Bible's authored character-dict key
    # casing ("Luca") and the backend Entity.key casing ("luca") are two
    # independently-authored strings that are not guaranteed to match
    # exactly even when they refer to the same Character -- every match
    # below is casefolded, never exact-string-only, so a real Character
    # cannot silently disappear from context purely over casing.
    result: dict[str, Any] = {}
    any_canonical_current_state = False
    present_keys_cf = {str(item).casefold() for item in (relevant_keys or ())}
    relationships = value.get("relationships")
    included_relationships: list[dict[str, Any]] = []
    relevant_keys_expanded_cf = set(present_keys_cf)
    if isinstance(relationships, list) and present_keys_cf:
        for item in relationships:
            if not isinstance(item, dict):
                continue
            char_a = str(item.get("character_a", ""))
            char_b = str(item.get("character_b", ""))
            if char_a.casefold() in present_keys_cf or char_b.casefold() in present_keys_cf:
                included_relationships.append(item)
                relevant_keys_expanded_cf.add(char_a.casefold())
                relevant_keys_expanded_cf.add(char_b.casefold())
    elif isinstance(relationships, list) and not present_keys_cf:
        # No present-entity signal available (e.g. an isolated fixture) --
        # fail open to the previous positional cap rather than silently
        # sending zero relationship context.
        included_relationships = [item for item in relationships[:4] if isinstance(item, dict)]

    characters = value.get("characters")
    if isinstance(characters, dict):
        selected_names = (
            [name for name in characters if str(name).casefold() in relevant_keys_expanded_cf]
            if relevant_keys_expanded_cf
            else list(characters.keys())
        )
        # LF2-R4T-F14-B3-3: physical/spatial current state (location/pose/
        # gaze/emotional_state) has no other home and still comes from the
        # per-Clip StoryLedger. Current KNOWLEDGE now comes exclusively from
        # StoryMemory.character_knowledge (the richer, epistemic_status-
        # aware B3 canonical model) -- NOT duplicated from the ledger's
        # plain knowledge list, which stays in canonical_reality.
        # approved_story_state_ledgers only for its OWN unique fields (see
        # _compact_story_state_ledgers_for_planner). Never mixes AUTHORED_
        # BASELINE (character_fields above) with APPROVED_CANONICAL_
        # CURRENT_STATE into one ambiguous block -- canonical_current_state
        # stays a clearly separate, explicitly-labeled sub-key.
        ledger_characters = {
            str(item["entity_key"]).casefold(): item
            for item in ((current_state_ledgers or {}).get("character_states") or [])
            if isinstance(item, dict) and item.get("entity_key")
        }
        memory_knowledge = (story_memory or {}).get("character_knowledge") or {}
        knowledge_by_entity_cf = {
            str(entity_key).casefold(): items
            for entity_key, items in memory_knowledge.items()
            if isinstance(items, list)
        }
        result["characters"] = {}
        for name in selected_names:
            item = characters.get(name)
            if not isinstance(item, dict):
                continue
            compact = _pick_compact(item, character_fields)
            canonical_current: dict[str, Any] = {}
            ledger_entry = ledger_characters.get(str(name).casefold())
            if ledger_entry is not None:
                canonical_current.update({
                    key: ledger_entry[key]
                    for key in ("location", "emotional_state", "pose", "gaze")
                    if ledger_entry.get(key)
                })
            knowledge_items = knowledge_by_entity_cf.get(str(name).casefold())
            if knowledge_items:
                # Audit-only fields (stable_id/evidence_detail/source_clip_index)
                # stay out of the Planner-facing projection (sec. 16/17) --
                # epistemic meaning is preserved, forensic provenance is not.
                canonical_current["knowledge"] = [
                    {"epistemic_status": kitem.get("epistemic_status"), "fact_summary": kitem.get("fact_summary")}
                    for kitem in knowledge_items
                    if isinstance(kitem, dict)
                ]
            if canonical_current:
                # LF2-R4T-F14-B3-4: no per-item "authority" label -- every
                # canonical_current_state block here is unconditionally
                # APPROVED_CANONICAL_CURRENT_STATE by construction, so one
                # section-level declaration (canonical_current_state_authority,
                # set below) is unambiguous and equivalent, removing real,
                # measured per-item repetition (~8-13 tokens each).
                compact["canonical_current_state"] = canonical_current
                any_canonical_current_state = True
            result["characters"][str(name)] = compact

    if included_relationships or isinstance(relationships, list):
        # LF2-R4T-F14-B3-3: relationship current state is sourced ONLY from
        # StoryMemory.relationship_state (the single canonical current-
        # state model) -- the older ledger-based relationship_states read
        # is removed here because, since F14-B3-2's actual_ending_state
        # enrichment, the two carried byte-identical content in practice
        # (confirmed BYTE_TEXT_DUPLICATION, see the F14-B3-3 acceptance
        # report). approved_story_state_ledgers.relationship_states still
        # exists in canonical_reality for entity_a/entity_b provenance, with
        # the duplicated fields stripped (_compact_story_state_ledgers_for_planner).
        memory_relationships = (story_memory or {}).get("relationship_state") or {}
        compacted_relationships = []
        for item in included_relationships:
            compact = _pick_compact(item, tuple(item.keys()))
            pair_key = relationship_pair_key(
                str(item.get("character_a", "")).casefold(), str(item.get("character_b", "")).casefold()
            )
            state = memory_relationships.get(pair_key)
            if isinstance(state, dict):
                canonical_current = {
                    key: state[key]
                    for key in ("closeness", "trust", "current_tension", "unspoken_issue", "current_bid")
                    if state.get(key)
                }
                if canonical_current:
                    compact["canonical_current_state"] = canonical_current
                    any_canonical_current_state = True
            compacted_relationships.append(compact)
        result["relationships"] = compacted_relationships

    if any_canonical_current_state:
        result["canonical_current_state_authority"] = "APPROVED_CANONICAL_CURRENT_STATE"

    for section, fields in (
        ("world", world_fields),
        ("directing", directing_fields),
        ("audio", audio_fields),
    ):
        section_value = value.get(section)
        if isinstance(section_value, dict):
            result[section] = _pick_compact(section_value, fields)
    return result


def _pick_compact(value: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {
        key: _compact_value(value[key])
        for key in fields
        if key in value and value[key] not in (None, "", [], {})
    }


def _compact_value(value: Any, *, depth: int = 0) -> Any:
    if isinstance(value, str):
        return _compact_text(value, 700)
    if isinstance(value, list):
        return [_compact_value(item, depth=depth + 1) for item in value[:16]]
    if isinstance(value, dict):
        if depth >= 2:
            return _compact_text(value, 700)
        return {
            str(key): _compact_value(item, depth=depth + 1)
            for key, item in list(value.items())[:24]
        }
    return value


def _compact_position(value: dict[str, Any]) -> dict[str, Any]:
    return {
        key: _compact_text(value[key], 700) if isinstance(value[key], str) else value[key]
        for key in ("id", "sequence_number", "title", "location", "purpose", "goal", "conflict")
        if key in value and value[key] not in (None, "", [], {})
    }


def _compact_current_beat(value: dict[str, Any]) -> dict[str, Any]:
    result = _compact_position(value)
    for key in ("objective", "trigger", "required_change", "exit_condition", "dialogue_intent", "visual_intent", "next_story_pressure", "min_clip_budget", "target_clip_budget", "max_clip_budget"):
        if key in value and value[key] not in (None, "", [], {}):
            result[key] = _compact_text(value[key], 900) if isinstance(value[key], str) else value[key]
    result["required_events"] = list(normalize_beat_events(value.get("required_event_records") or value.get("required_events", [])))
    return result


def _compact_beat_plan(value: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "beat_id", "beat_clip_number", "min_clip_budget", "target_clip_budget", "max_clip_budget",
        "accepted_clip_count", "required_event_ids_satisfied", "required_event_ids_remaining",
        "required_events_remaining", "required_events_satisfied", "allowed_event_ids_this_clip",
        "reserved_event_ids_for_future_clips", "allowed_events_this_clip",
        "reserved_events_for_future_clips",
        "exit_condition_met_by_actual_evidence", "exit_eligible", "dramatic_unit", "bridge_allowed", "exit_intent",
        "schedule_version", "current_scheduled_unit", "remaining_scheduled_units",
        "recently_completed_unit_ids", "do_not_repeat_unit_ids",
    )
    return {key: value[key] for key in keys if key in value}


def _compact_envelope(value: dict[str, Any]) -> dict[str, Any]:
    keys = ("beat_id", "beat_clip_number", "beat_min_clips", "beat_target_clips", "beat_max_clips", "exit_eligible", "temporal_transition_authorized")
    return {key: value[key] for key in keys if key in value}


def _compact_accepted_clip(value: dict[str, Any]) -> dict[str, Any]:
    result = {key: value[key] for key in ("clip_id", "clip_index", "purpose", "completed_events") if key in value}
    result["actions"] = _compact_text(value.get("actions"), 500)
    clip_spec = value.get("clip_spec") or {}
    if isinstance(clip_spec, dict):
        for key in ("shot_intent", "scene_director_plan", "spatial_blocking", "camera"):
            if clip_spec.get(key) not in (None, "", {}, []):
                result[key] = clip_spec[key]
    ending = value.get("actual_ending_state") or {}
    if isinstance(ending, dict):
        result["actual_ending"] = _compact_previous_ending(ending)
    return result


def _accepted_clip_spec_projection(item: Any) -> dict[str, Any]:
    raw = (item.canonical_candidate.clip_spec_json if item.canonical_candidate else {}) or {}
    return {
        key: raw[key]
        for key in (
            "dialogue_turns", "shot_intent", "scene_director_plan",
            "spatial_blocking", "camera",
            # PR-4: additive -- these were previously dropped from the
            # accepted-Clip history projection entirely, making a rolling-
            # window story-progress/emotional-repetition detector unable to
            # see historical values. No existing consumer reads a key
            # beyond the five above, so this is purely additive.
            "clip_mode", "beat_events_advanced", "emotional_goal",
            "relationship_change", "subtext",
        )
        if raw.get(key) not in (None, "", {}, [])
    }


_ENVIRONMENT_AUTHORITY_WHITELIST = (
    "description", "location", "emotion", "source_clip_id", "source_candidate_id",
    "character_states", "environment_state", "story_state",
    "camera_state", "continuity_notes", "speaker_boundary", "confirmation_mode", "evidence",
)


def filter_environment_authority(value: dict[str, Any] | None) -> dict[str, Any]:
    """Whitelist a raw ending/environment-authority dict before prompt use.

    Shared by the planner-input projection (below) and every place a raw
    ``previous_actual_ending_state``/``current_temporal_authority`` dict is
    passed into prompt-building code that iterates all keys -- forensic-only
    fields such as ``_debug_legacy_validation_error`` (see
    ``review_command_service.py``) must never reach model-facing or
    internal-evidence prompt text.
    """
    if not value:
        return {}
    return {
        key: value[key]
        for key in _ENVIRONMENT_AUTHORITY_WHITELIST
        if key in value and value[key] not in (None, {}, "")
    }


def _compact_previous_ending(value: dict[str, Any]) -> dict[str, Any]:
    """Expose actual continuity evidence while excluding historical story identity."""
    return filter_environment_authority(value)


def _compact_entry_state(value: dict[str, Any]) -> dict[str, Any]:
    result = {key: value[key] for key in ("description", "character_states", "environment_state", "camera_state", "continuity_notes", "speaker_boundary") if key in value}
    return result


def _compact_dialogue_line(value: dict[str, Any]) -> dict[str, Any]:
    return {key: value[key] for key in ("line_id", "speaker_key", "text", "language", "delivery") if key in value}


def _compact_constraints(value: dict[str, Any]) -> dict[str, Any]:
    return {key: value[key] for key in ("video_context", "audio_context", "default_continuation_profile", "fallback_continuation_profile") if key in value}


def _compact_pacing(value: dict[str, Any]) -> dict[str, Any]:
    return {key: value[key] for key in ("episode_target_runtime_sec", "accepted_clip_count", "accepted_effective_runtime_sec", "planned_clip_count", "runtime_geometry_status") if key in value}


def _compact_episode_bible(value: dict[str, Any], episode: dict[str, Any]) -> dict[str, Any]:
    keys = ("title", "genre", "tone", "premise", "theme", "central_question", "opening_state", "ending_state")
    result = {key: value[key] for key in keys if key in value}
    if not result.get("title"):
        result["title"] = episode.get("title")
    return result


def stable_planner_json(payload: dict[str, Any]) -> str:
    """Serialize planner input deterministically for latency/evidence checks."""

    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _ledger_entry_identity_resolver(entry: Any) -> tuple[dict[str, str], dict[int, str]]:
    """Backend-authoritative identity evidence for ONE historical
    StoryLedgerEntry: the exact SpeakerBinding set locked on the Candidate
    that produced it (persisted on ``Candidate.clip_spec_json["bindings"]``
    at compile time, never re-derived from current/live reference state).
    Returns the same ``(by_raw, by_index)`` shape
    ``production.speaker_binding.build_identity_resolution_map`` produces --
    empty when the Candidate/bindings cannot be read, meaning "no evidence",
    never "assume identity from order".
    """
    from h3_studio.production.speaker_binding import SpeakerBinding, build_identity_resolution_map

    candidate = getattr(entry, "candidate", None)
    raw_bindings = (candidate.clip_spec_json or {}).get("bindings") if candidate is not None else None
    if not isinstance(raw_bindings, list):
        return {}, {}
    bindings: list[SpeakerBinding] = []
    for item in raw_bindings:
        if not isinstance(item, dict):
            continue
        try:
            bindings.append(SpeakerBinding.model_validate(item))
        except Exception:
            # A malformed historical binding record proves nothing; skip it
            # rather than guessing -- its keys stay unresolved below.
            continue
    return build_identity_resolution_map(bindings)


def _resolve_ledger_key(raw_key: str, by_raw: dict[str, str], by_index: dict[int, str]) -> str | None:
    """Resolve one historical ledger entity key using ONLY the evidence
    ``_ledger_entry_identity_resolver`` proved for that entry's own
    Candidate -- never positional/order-based inference. Returns ``None``
    (unresolved) rather than guessing when the evidence cannot prove it."""
    from h3_studio.production.speaker_binding import resolve_character_identity

    return resolve_character_identity(raw_key, by_raw, by_index)


def _merge_story_state_ledgers(entries: Any) -> dict[str, Any]:
    """Accumulate normalized ledgers across accepted Clips, last-write-wins
    per entity (character_states by entity_key, relationship_states by the
    unordered {entity_a, entity_b} pair, prop_states by prop_key), keeping
    scene_temporal_state from the most recent entry only (it is inherently
    a single current snapshot, not per-entity). ``entries`` must already be
    ordered ascending by clip_index.

    LF2-R4T-F14-B2: each entry's ``entity_key``/``entity_a``/``entity_b`` is
    resolved to real backend speaker_key identity, using that entry's own
    Candidate's locked SpeakerBinding evidence -- read-time normalization
    for historical rows written before the F14-B2 write-side fix (see
    planning/execution_contract.py::_normalize_local_character_state_keys),
    with NO rewrite of the persisted StoryLedgerEntry rows themselves. A key
    that cannot be proven (no Candidate/binding evidence, or a genuinely
    unrecognized label) is excluded from canonical state and instead
    reported under "unresolved_historical_entities" -- never guessed from
    position/order, never silently discarded without a trace.
    """
    characters: dict[str, dict[str, Any]] = {}
    relationships: dict[frozenset[str], dict[str, Any]] = {}
    props: dict[str, dict[str, Any]] = {}
    scene_temporal_state: dict[str, Any] = {}
    unresolved: list[dict[str, Any]] = []
    for entry in entries:
        normalized = (entry.context_json or {}).get("normalized_ledgers") or {}
        by_raw, by_index = _ledger_entry_identity_resolver(entry)
        for item in normalized.get("character_states") or []:
            if not (isinstance(item, dict) and item.get("entity_key")):
                continue
            resolved_key = _resolve_ledger_key(str(item["entity_key"]), by_raw, by_index)
            if resolved_key is None:
                unresolved.append({"kind": "character_state", "raw_entity_key": str(item["entity_key"]),
                                    "clip_index": getattr(entry, "clip_index", None)})
                continue
            characters[resolved_key] = {**item, "entity_key": resolved_key}
        for item in normalized.get("relationship_states") or []:
            if not (isinstance(item, dict) and item.get("entity_a") and item.get("entity_b")):
                continue
            resolved_a = _resolve_ledger_key(str(item["entity_a"]), by_raw, by_index)
            resolved_b = _resolve_ledger_key(str(item["entity_b"]), by_raw, by_index)
            if resolved_a is None or resolved_b is None:
                unresolved.append({"kind": "relationship_state", "raw_entity_a": str(item["entity_a"]),
                                    "raw_entity_b": str(item["entity_b"]),
                                    "clip_index": getattr(entry, "clip_index", None)})
                continue
            key = frozenset((resolved_a, resolved_b))
            relationships[key] = {**item, "entity_a": resolved_a, "entity_b": resolved_b}
        for item in normalized.get("prop_states") or []:
            if isinstance(item, dict) and item.get("prop_key"):
                props[str(item["prop_key"])] = item
        if normalized.get("scene_temporal_state"):
            scene_temporal_state = normalized["scene_temporal_state"]
    return {
        "character_states": list(characters.values()),
        "relationship_states": list(relationships.values()),
        "prop_states": list(props.values()),
        "scene_temporal_state": scene_temporal_state,
        **({"unresolved_historical_entities": unresolved} if unresolved else {}),
    }


def build_story_packet_context(
    episode: Episode, *, runtime_first_enabled: bool
) -> dict[str, Any]:
    """LF2-R4T-F14-Q3: ``runtime_first_enabled`` is required -- no silent
    default. Resolve it centrally via
    ``core.config.resolve_runtime_first_enabled`` before calling."""
    progress = resolve_story_progress(episode, runtime_first_enabled=runtime_first_enabled)
    next_position = (
        resolve_story_position_for_next_clip(episode, runtime_first_enabled=runtime_first_enabled)
        if progress.resolved
        else None
    )
    current_act = current_scene = current_beat = None
    for act in episode.acts:
        for scene in act.scenes:
            for candidate in scene.beats:
                if (
                    str(act.id) == progress.act_id
                    and str(scene.id) == progress.scene_id
                    and str(candidate.id) == progress.beat_id
                ):
                    current_act, current_scene, current_beat = act, scene, candidate
    # SQLAlchemy relationship order is not a story-order guarantee.  The
    # approved clip index is the only safe ordering for canonical history and
    # the previous actual ending supplied to the next planner.
    all_accepted = sorted(
        (item for item in episode.clips if item.status.value == "ACCEPTED"),
        key=lambda item: item.clip_index,
    )
    accepted = all_accepted[-5:]
    previous_actual_ending_state = (
        dict(all_accepted[-1].actual_ending_state_json or {}) if all_accepted else {}
    )
    # F9 Section 17: the planner must actually consume the ledgers F8 wrote.
    # Relationship/prop state has no other source. Only the most recently
    # approved Clip's ledger is authoritative — a rejected Candidate's
    # proposal was never written here in the first place (F8
    # candidate_approval.py only builds ledgers on approve_candidate).
    story_state_ledgers: dict[str, Any] = {}
    if all_accepted:
        ledger_session = object_session(episode)
        if ledger_session is not None:
            # LF2-R4T-F14-B: accumulate every accepted Clip's StoryLedgerEntry
            # (ascending clip_index, last-write-wins per entity) instead of
            # only the most recently approved Clip's ledger. F14-A traced
            # this and found the single-latest-ledger read as a real gap:
            # a relationship/character state established several Clips ago
            # silently disappears from context the moment a Clip that does
            # not mention that entity is approved, even though nothing
            # canonically changed it. See F14-B acceptance report Sec. 7.
            all_ledgers = ledger_session.scalars(
                select(StoryLedgerEntry)
                .where(
                    StoryLedgerEntry.episode_id == episode.id,
                    StoryLedgerEntry.clip_id.in_([item.id for item in all_accepted]),
                )
                .order_by(StoryLedgerEntry.clip_index.asc())
            ).all()
            story_state_ledgers = _merge_story_state_ledgers(all_ledgers)
    # PR-3A: bounded retrieval of approved evidence from Clips older than
    # the recent-5 window, targeted only at entities an UnresolvedThread
    # explicitly names -- see story/historical_evidence.py. Never fires for
    # an Episode with no explicit related_entity_keys signal.
    older_approved_evidence: tuple[dict[str, Any], ...] = ()
    if all_accepted:
        evidence_session = object_session(episode)
        if evidence_session is not None:
            older_entity_keys = resolve_related_entity_keys(
                dict(episode.story_projection.memory_json if episode.story_projection else {})
            )
            if older_entity_keys:
                below_clip_index = min(item.clip_index for item in accepted)
                older_approved_evidence = resolve_relevant_older_evidence(
                    evidence_session,
                    episode,
                    entity_keys=older_entity_keys,
                    below_clip_index=below_clip_index,
                )
    project_settings = dict(episode.project.settings_json or {})
    project_defaults = {
        k: project_settings[k]
        for k in (
            "narrative_style",
            "tone_guidance",
            "dialogue_guidance",
            "camera_guidance",
            "audio_guidance",
            "global_creative_notes",
        )
        if k in project_settings
    }
    # 1. 提取或初始化 CreativeDirectorContext
    bible_json = dict(episode.bible_json or {})
    raw_context = bible_json.get("creative_director_context", {})
    if not isinstance(raw_context, dict):
        raw_context = {}

    # 建立 Pydantic 物件以確保型別合規
    try:
        creative_ctx = CreativeDirectorContext.model_validate(raw_context)
    except Exception:
        creative_ctx = CreativeDirectorContext()

    provenance = {}

    # 2. 自動進行既存故事欄位的 Fallback 融合與 Provenance 記錄
    visual_style = _effective_style(episode)
    current_temporal_state = project_current_temporal_authority(
        current_scene, current_beat, visual_style
    )
    scene_transition_payload = dict(current_scene.transition_json or {}) if current_scene else {}
    cur_scene_id = str(current_scene.id) if current_scene and getattr(current_scene, "id", None) else None
    prev_scene_id = (
        str(all_accepted[-1].scene_id)
        if all_accepted and getattr(all_accepted[-1], "scene_id", None)
        else None
    )
    if prev_scene_id and "scene_id" not in previous_actual_ending_state:
        previous_actual_ending_state["scene_id"] = prev_scene_id

    resolved_transition = resolve_scene_transition_authority_with_provenance(
        current_temporal_state,
        previous_actual_ending_state,
        explicit_transition=scene_transition_payload.get("execution_transition"),
        current_scene_id=cur_scene_id,
        previous_scene_id=prev_scene_id,
    )
    scene_transition_authority = resolved_transition.mode
    scene_transition_provenance = resolved_transition.provenance
    current_temporal_state["scene_transition_mode"] = scene_transition_authority.value
    current_temporal_state["transition_provenance"] = scene_transition_provenance.value
    provenance["scene_transition_authority"] = scene_transition_provenance.value
    future_arc = future_lighting_arc(visual_style)

    # A. Directing Language Fallbacks
    directing = creative_ctx.directing
    dir_updates = {}

    if not directing.visual_grammar and visual_style:
        dir_updates["visual_grammar"] = visual_style
        provenance["creative_director_context.directing.visual_grammar"] = "PROJECT"
    elif directing.visual_grammar:
        provenance["creative_director_context.directing.visual_grammar"] = "EPISODE_BIBLE"

    if not directing.camera_grammar and project_defaults.get("camera_guidance"):
        dir_updates["camera_grammar"] = str(project_defaults["camera_guidance"])
        provenance["creative_director_context.directing.camera_grammar"] = "PROJECT"
    elif directing.camera_grammar:
        provenance["creative_director_context.directing.camera_grammar"] = "EPISODE_BIBLE"

    if not directing.editing_rhythm and project_defaults.get("narrative_style"):
        dir_updates["editing_rhythm"] = str(project_defaults["narrative_style"])
        provenance["creative_director_context.directing.editing_rhythm"] = "PROJECT"
    elif directing.editing_rhythm:
        provenance["creative_director_context.directing.editing_rhythm"] = "EPISODE_BIBLE"

    if dir_updates:
        # 在 pydantic v2 中可以使用 model_copy
        creative_ctx = creative_ctx.model_copy(
            update={"directing": creative_ctx.directing.model_copy(update=dir_updates)}
        )

    # B. Audio Language Fallbacks
    audio = creative_ctx.audio
    audio_updates = {}

    if not audio.dialogue_priority and project_defaults.get("dialogue_guidance"):
        audio_updates["dialogue_priority"] = str(project_defaults["dialogue_guidance"])
        provenance["creative_director_context.audio.dialogue_priority"] = "PROJECT"
    elif audio.dialogue_priority:
        provenance["creative_director_context.audio.dialogue_priority"] = "EPISODE_BIBLE"

    if not audio.ambience_philosophy and project_defaults.get("audio_guidance"):
        audio_updates["ambience_philosophy"] = str(project_defaults["audio_guidance"])
        provenance["creative_director_context.audio.ambience_philosophy"] = "PROJECT"
    elif audio.ambience_philosophy:
        provenance["creative_director_context.audio.ambience_philosophy"] = "EPISODE_BIBLE"

    if audio_updates:
        creative_ctx = creative_ctx.model_copy(
            update={"audio": creative_ctx.audio.model_copy(update=audio_updates)}
        )

    # C. 標記其餘 Creative Context 區段來源
    for name in creative_ctx.characters:
        provenance[f"creative_director_context.characters.{name}"] = "CHARACTER_BIBLE"
    if creative_ctx.relationships:
        provenance["creative_director_context.relationships"] = "RELATIONSHIP"
    provenance["creative_director_context.world"] = "WORLD_BIBLE"
    provenance["story_memory"] = "STORY_MEMORY"
    provenance["previous_actual_ending_state"] = "ACTUAL_ENDING_STATE"
    provenance["recent_accepted_clips"] = "APPROVED_HISTORY"
    provenance["older_approved_evidence"] = "APPROVED_HISTORY_RETRIEVAL"

    # 3. 解析 BACKEND-DERIVED 資訊
    session = object_session(episode)
    valid_speakers = []
    authored_dialogue_lines: list[dict[str, Any]] = []
    production_bindings: tuple[dict[str, Any], ...] = ()
    preset_summary = None
    if session is not None:
        try:
            # ReferencePresetMember is the current production authority.  The
            # old ReferenceBinding table is only a legacy workflow binding and
            # is not guaranteed to contain the project's speaker graph.
            active_preset = resolve_effective_reference_preset(
                session, episode.project_id, episode=episode
            )
            if active_preset is not None:
                preset_summary = (
                    f"{active_preset.display_name} "
                    f"(key: {active_preset.key}, v{active_preset.version})"
                )
                provenance["reference_preset_summary"] = "REFERENCE_AUTHORITY"

                # This is deliberately persisted in the planner packet.  It
                # lets the proposal compiler derive executable identity from
                # the locked preset instead of manufacturing slots from
                # speaker order or accepting LLM-provided bindings.
                production_bindings = production_speaker_bindings(
                    session, active_preset
                )
                if production_bindings:
                    provenance["speaker_bindings"] = "REFERENCE_PRESET_AUTHORITY"

            if active_preset is not None:
                valid_speakers = sorted(
                    {
                        member.speaker.key
                        for member in active_preset.members
                        if member.is_active
                        and member.speaker_id is not None
                        and member.speaker is not None
                        and member.speaker.project_id == episode.project_id
                    }
                )
            prompt_setting = session.get(EpisodePromptSetting, episode.id)
            if prompt_setting is not None and prompt_setting.prompt_compiler == "v3":
                reg_chars = list(
                    session.scalars(
                        select(PromptCharacter)
                        .where(PromptCharacter.project_id == episode.project_id)
                        .order_by(PromptCharacter.speaker_key)
                    )
                )
                valid_speakers = sorted({*valid_speakers, *(c.speaker_key for c in reg_chars)})
            # Keep compatibility with older projects whose locked workflow
            # bindings predate ReferencePresetMember speaker links.
            if not valid_speakers:
                legacy_bindings = session.scalars(
                    select(ReferenceBinding).where(
                        ReferenceBinding.is_active.is_(True),
                        ReferenceBinding.is_locked.is_(True),
                    )
                ).all()
                valid_speakers = sorted(
                    {
                        binding.speaker_key
                        for binding in legacy_bindings
                        if binding.speaker_key
                        and binding.reference is not None
                        and binding.reference.project_id == episode.project_id
                    }
                )
            if valid_speakers:
                provenance["valid_speakers"] = "REFERENCE_AUTHORITY"
            if current_beat is not None:
                try:
                    authored_dialogue_lines = [
                        {
                            "id": str(line.id),
                            "line_id": line.line_key,
                            "line_key": line.line_key,
                            "speaker_key": line.speaker_key,
                            "text": line.text,
                            "language": line.language,
                            "delivery": list(line.delivery_json or []),
                            "beat_id": str(line.beat_id) if line.beat_id else None,
                            "source": line.source,
                        }
                        for line in session.scalars(
                            select(DialogueLine)
                            .where(
                                DialogueLine.episode_id == episode.id,
                                DialogueLine.beat_id == current_beat.id,
                                DialogueLine.is_active.is_(True),
                            )
                            .order_by(DialogueLine.sequence_number)
                        ).all()
                    ]
                    if authored_dialogue_lines:
                        provenance["authored_dialogue_lines"] = "AUTHORED_DIALOGUE_AUTHORITY"
                except Exception:
                    # Pre-migration databases remain readable; the next
                    # migration creates this optional authority table.
                    authored_dialogue_lines = []
        except ReferenceAuthorityError:
            # Legacy projects may have a valid locked ReferenceBinding graph
            # but no Subject/Speaker rows yet. Keep the packet usable while
            # preserving the fail-closed render check later in preparation.
            legacy_bindings = session.scalars(
                select(ReferenceBinding).where(
                    ReferenceBinding.is_active.is_(True),
                    ReferenceBinding.is_locked.is_(True),
                )
            ).all()
            legacy_by_speaker: dict[str, dict[str, Any]] = {}
            for binding in legacy_bindings:
                if not binding.speaker_key:
                    continue
                if binding.reference is None or binding.reference.project_id != episode.project_id:
                    continue
                key = binding.speaker_key
                item = legacy_by_speaker.setdefault(
                    key,
                    {
                        "speaker_key": key,
                        "subject_index": len(legacy_by_speaker) + 1,
                        "character_label": binding.entity_label or key,
                        "picture_slot_indexes": (),
                        "audio_slot_index": 1,
                    },
                )
                if binding.slot_kind is not None and binding.slot_kind.value == "PICTURE":
                    item["picture_slot_indexes"] = (
                        *item["picture_slot_indexes"],
                        binding.slot_index,
                    )
                elif binding.slot_kind is not None and binding.slot_kind.value == "AUDIO":
                    item["audio_slot_index"] = binding.slot_index
            production_bindings = tuple(legacy_by_speaker.values())
            valid_speakers = sorted(legacy_by_speaker)
            if valid_speakers:
                provenance["valid_speakers"] = "LEGACY_REFERENCE_BINDING_AUTHORITY"

    # 4. 決策當前 Workflow 角色與限制
    clip_index = next_position.clip_index if next_position else len(all_accepted) + 1
    workflow_role = "START" if clip_index == 1 else "CONTINUE"
    provenance["workflow_role"] = "PRODUCTION_CONTEXT"

    production_constraints = {
        "video_context": 22,
        "audio_context": 22,
        "default_continuation_profile": "22/22 (CONTINUE)",
        "fallback_continuation_profile": "22/5 (SPEAKER_FIX)",
        "speaker_bindings": [dict(item) for item in production_bindings],
    }
    provenance["production_constraints"] = "PRODUCTION_CONTEXT"

    # LF2-R4T-F14-C2: reuse the single StoryExecutionAuthority.beat_plan()
    # path (the same one resolve_story_position_for_next_clip already used
    # to compute next_position) instead of directly re-invoking the legacy
    # build_beat_execution_plan() pure function here -- both are
    # deterministic given identical inputs, but going through the shared
    # entry point guarantees the Planner-visible plan can never diverge
    # from runtime-first LIVE authority (avoids exactly the split-authority
    # risk this batch's authorization calls out).
    packet_session = object_session(episode)
    beat_execution_plan = (
        StoryExecutionAuthority.beat_plan(
            current_beat, all_accepted, session=packet_session,
            episode=episode, runtime_first_enabled=runtime_first_enabled,
        ).to_dict()
        if current_beat is not None and next_position is not None
        else {}
    )
    geometry = dict((episode.settings_json or {}).get("runtime_geometry") or {})
    effective_footage = float(
        geometry.get(
            "start_effective_duration_sec" if workflow_role == "START" else "continuation_effective_duration_sec",
            5.166667 if workflow_role == "START" else 4.25,
        )
    )
    authored_speaker_sequence = tuple(
        str(item.get("speaker_key"))
        for item in authored_dialogue_lines
        if isinstance(item, dict) and item.get("speaker_key")
    )
    speech_envelope = build_speech_production_envelope(
        effective_new_footage_sec=effective_footage,
        silent_head_sec=0.0,
        silent_tail_sec=0.0,
        speaker_keys=tuple(valid_speakers),
        speaker_sequence=authored_speaker_sequence if authored_speaker_sequence else None,
        current_dramatic_unit=str(beat_execution_plan.get("dramatic_unit") or ""),
    ).model_dump(mode="json")
    if packet_session is not None and current_beat is not None and next_position is not None and beat_execution_plan:
        StoryExecutionAuthority.ensure_schedule_record(
            packet_session,
            episode,
            current_beat,
            StoryExecutionAuthority.beat_plan(
                current_beat, all_accepted, session=packet_session,
                episode=episode, runtime_first_enabled=runtime_first_enabled,
            ),
        )
    pacing = {
        "schema_version": PACING_SCHEMA_VERSION,
        "beat_execution_plan": beat_execution_plan,
        "episode_target_runtime_sec": float(episode.target_runtime_sec),
        "accepted_clip_count": len(all_accepted),
        "accepted_effective_runtime_sec": round(
            sum(_duration(item) for item in all_accepted), 6
        ),
        "planned_clip_count": 0,
        "budget_source": "AUTHORED_ACT_SCENE_BEAT",
        "runtime_geometry_status": "REQUIRES_VALIDATED_WORKFLOW_PROFILE",
    }
    if packet_session is not None:
        from h3_studio.planning.h3_prompt_v3.expansion import planned_runtime

        turns_runtime = planned_runtime(packet_session, episode.id)
        if turns_runtime["turn_clips"]:  # real frame counts of expanded speaking-turn Clips (absent when unused)
            pacing["planned_turn_runtime_sec"] = turns_runtime["pending_seconds"]
    try:
        accepted_runtime = pacing.get("accepted_effective_runtime_sec", 0.0)
        if not isinstance(accepted_runtime, (int, float)):
            raise ValueError("accepted runtime geometry is invalid")
        runtime_allocation = EpisodeRuntimeAllocator().allocate(
            episode,
            start_effective_duration_sec=float(
                geometry.get("start_effective_duration_sec", 5.166667)
            ),
            continuation_effective_duration_sec=float(
                geometry.get("continuation_effective_duration_sec", 4.25)
            ),
            accepted_effective_runtime_sec=float(accepted_runtime),
        )
        pacing.update(runtime_allocation)
        pacing["budget_source"] = "GEOMETRY_AWARE_EPISODE_RUNTIME_ALLOCATOR"
        pacing["runtime_geometry_status"] = "RESOLVED"
    except (TypeError, ValueError):
        # Keep the packet readable for legacy fixtures with incomplete
        # geometry. Candidate preparation still fails closed at the workflow
        # contract boundary.
        pacing["planned_clip_count"] = sum(
            int(scene.estimated_clip_budget or 0)
            for act in episode.acts
            for scene in act.scenes
        )
    provenance["pacing"] = "AUTHORED_BUDGET_AND_APPROVED_ACTUAL_EVIDENCE"

    # 5. Deduplicate episode_bible to avoid sending massive nested creative_director_context twice
    bounded_bible = dict(episode.bible_json or {})
    bounded_bible.pop("creative_director_context", None)

    authority_sections = {
        "episode_bible": bounded_bible,
        "current_act": _act(current_act),
        "current_scene": _scene(current_scene),
        "current_beat": _beat(current_beat),
        "beat_progress": asdict(next_position) if next_position is not None else {},
        "story_memory": dict(
            episode.story_projection.memory_json if episode.story_projection else {}
        ),
        "recent_accepted_clips": [
            {
                "clip_id": str(item.id),
                "clip_index": item.clip_index,
                "purpose": item.purpose,
                "clip_spec": _accepted_clip_spec_projection(item),
                "actual_ending_state": dict(item.actual_ending_state_json or {}),
            }
            for item in accepted
        ],
        "previous_actual_ending_state": previous_actual_ending_state,
        "story_state_ledgers": story_state_ledgers,
        "current_temporal_authority": current_temporal_state,
        "scene_transition_authority": scene_transition_authority,
        "scene_transition_provenance": scene_transition_provenance,
        "future_lighting_arc": future_arc,
        "creative_director_context": creative_ctx.model_dump(mode="json"),
    }

    # Validate the two named projections once, then serialize those exact
    # values into StoryPacket. This keeps inspectors, planner payloads and
    # candidate evidence on the same immutable authority shape.
    story_authority = (
        StoryAuthoritySnapshot(
            project_id=str(episode.project_id),
            episode_id=str(episode.id),
            act_id=str(current_act.id),
            scene_id=str(current_scene.id),
            beat_id=str(current_beat.id),
            act_title=current_act.title,
            scene_title=current_scene.title,
            beat_title=current_beat.title,
            clip_index=clip_index,
            beat_clip_number=next_position.beat_clip_number if next_position else 1,
            min_clip_budget=current_beat.min_clip_budget,
            target_clip_budget=current_beat.target_clip_budget,
            max_clip_budget=current_beat.max_clip_budget,
            exit_condition=str(current_beat.exit_condition or ""),
            accepted_clip_count=next_position.accepted_clip_count if next_position else 0,
            required_event_ids_satisfied=(
                tuple(next_position.required_event_ids_satisfied) if next_position else ()
            ),
            required_event_ids_remaining=(
                tuple(next_position.required_event_ids_remaining) if next_position else ()
            ),
            required_event_titles_satisfied=tuple(
                beat_execution_plan.get("required_events_satisfied") or []
            ),
            required_event_titles_remaining=tuple(
                beat_execution_plan.get("required_events_remaining") or []
            ),
            allowed_event_ids_this_clip=tuple(
                beat_execution_plan.get("allowed_event_ids_this_clip") or []
            ),
            reserved_event_ids_for_future_clips=tuple(
                beat_execution_plan.get("reserved_event_ids_for_future_clips") or []
            ),
            exit_eligible=bool(beat_execution_plan.get("exit_eligible", False)),
            exit_intent=str(beat_execution_plan.get("exit_intent") or ""),
            schedule_status=str(beat_execution_plan.get("status") or ""),
            schedule_version=str(beat_execution_plan.get("schedule_version") or ""),
            current_scheduled_unit=beat_execution_plan.get("current_scheduled_unit") or {},
            remaining_scheduled_units=tuple(beat_execution_plan.get("remaining_scheduled_units") or []),
            recently_completed_unit_ids=tuple(beat_execution_plan.get("recently_completed_unit_ids") or []),
        ).to_dict()
        if current_act is not None and current_scene is not None and current_beat is not None
        else {}
    )
    planning_envelope = ClipPlanningEnvelope(
        project_id=str(episode.project_id),
        episode_id=str(episode.id),
        episode_target_runtime_sec=float(episode.target_runtime_sec),
        episode_remaining_runtime_sec=max(
            float(episode.target_runtime_sec)
            - float(str(pacing["accepted_effective_runtime_sec"])),
            0.0,
        ),
        act_id=str(current_act.id) if current_act else None,
        scene_id=str(current_scene.id) if current_scene else None,
        beat_id=str(current_beat.id) if current_beat else None,
        beat_title=current_beat.title if current_beat else None,
        beat_clip_number=next_position.beat_clip_number if next_position else 1,
        beat_min_clips=current_beat.min_clip_budget if current_beat else None,
        beat_target_clips=current_beat.target_clip_budget if current_beat else None,
        beat_max_clips=current_beat.max_clip_budget if current_beat else None,
        exit_condition=str(current_beat.exit_condition or "") if current_beat else "",
        beat_accepted_clips=next_position.accepted_clip_count if next_position else 0,
        remaining_required_events=tuple(
            beat_execution_plan.get("required_events_remaining") or []
        ),
        required_event_ids=tuple(beat_execution_plan.get("required_event_ids") or []),
        allowed_event_ids_this_clip=tuple(
            beat_execution_plan.get("allowed_event_ids_this_clip") or []
        ),
        reserved_event_ids_for_future_clips=tuple(
            beat_execution_plan.get("reserved_event_ids_for_future_clips") or []
        ),
        exit_eligible=bool(beat_execution_plan.get("exit_eligible", False)),
        previous_actual_ending_state=previous_actual_ending_state,
        current_temporal_state=current_temporal_state,
        future_lighting_arc=future_arc,
        temporal_transition_authorized=False,
        dramatic_unit=str(beat_execution_plan.get("dramatic_unit") or ""),
        bridge_allowed=bool(beat_execution_plan.get("bridge_allowed", False)),
        exit_intent=str(beat_execution_plan.get("exit_intent") or ""),
        schedule_version=str(beat_execution_plan.get("schedule_version") or ""),
        current_scheduled_unit=beat_execution_plan.get("current_scheduled_unit") or {},
        remaining_scheduled_units=tuple(beat_execution_plan.get("remaining_scheduled_units") or []),
        do_not_repeat_unit_ids=tuple(beat_execution_plan.get("do_not_repeat_unit_ids") or []),
    ).to_dict()

    return {
        "episode_title": episode.title,
        "episode": {
            "title": episode.title,
            "target_runtime_sec": float(episode.target_runtime_sec),
            "visual_style": _effective_style(episode),
            "story_memory": dict(
                episode.story_projection.memory_json if episode.story_projection else {}
            ),
        },
        "current_act": _act(current_act),
        "current_scene": _scene(current_scene),
        "current_beat": _beat(current_beat),
        "act_title": current_act.title if current_act else "Act Unknown",
        "scene_title": current_scene.title if current_scene else "Scene Unknown",
        "beat_title": current_beat.title if current_beat else "Beat Unknown",
        "clip_index": clip_index,
        "beat_progress": {
            "beat_clip_number": next_position.beat_clip_number if next_position else 0,
            "accepted_clip_count": next_position.accepted_clip_count if next_position else 0,
            "required_events_satisfied": list(next_position.required_events_satisfied)
            if next_position
            else [],
            "required_events_remaining": list(next_position.required_events_remaining)
            if next_position
            else [],
            "exit_condition_met": next_position.exit_condition_met if next_position else False,
            "status": next_position.status if next_position else progress.status,
            "min_clip_budget": current_beat.min_clip_budget if current_beat else None,
            "target_clip_budget": current_beat.target_clip_budget if current_beat else None,
            "max_clip_budget": current_beat.max_clip_budget if current_beat else None,
            "required_event_ids": list(next_position.required_event_ids) if next_position else [],
            "allowed_event_ids_this_clip": (
                list(next_position.allowed_event_ids_this_clip) if next_position else []
            ),
            "reserved_event_ids_for_future_clips": (
                list(next_position.reserved_event_ids_for_future_clips) if next_position else []
            ),
        },
        "goal": (current_scene.goal if current_scene and current_scene.goal else "Goal Unknown"),
        "conflict": (current_scene.conflict if current_scene and current_scene.conflict else "Conflict Unknown"),
        "entry_state": current_beat.entry_state_json if current_beat else {},
        "required_change": (current_beat.objective if current_beat and current_beat.objective else "Advance the beat"),
        "exit_state": current_beat.exit_state_json if current_beat else {},
        "canonical_history": tuple(
            {
                "clip_id": str(item.id),
                "clip_index": item.clip_index,
                "purpose": item.purpose,
                "clip_spec": _accepted_clip_spec_projection(item),
                "actions": (
                    (item.canonical_candidate.clip_spec_json or {}).get("actions")
                    if item.canonical_candidate is not None
                    else None
                ),
                "actual_ending_state": dict(item.actual_ending_state_json or {}),
            }
            for item in all_accepted
        ),
        "recent_accepted_clips": tuple(
            {
                "clip_id": str(item.id),
                "clip_index": item.clip_index,
                # PR-4: scopes a rolling-window story-progress-stall check to
                # the currently active Beat only -- a Clip belonging to an
                # earlier, already-exited Beat must never count toward it.
                "beat_id": str(item.beat_id) if item.beat_id else None,
                "purpose": item.purpose,
                "clip_spec": _accepted_clip_spec_projection(item),
                "actions": (
                    (item.canonical_candidate.clip_spec_json or {}).get("actions")
                    if item.canonical_candidate is not None
                    else None
                ),
                "actual_ending_state": dict(item.actual_ending_state_json or {}),
            }
            for item in accepted
        ),
        "older_approved_evidence": older_approved_evidence,
        "previous_actual_ending_state": previous_actual_ending_state,
        "story_state_ledgers": story_state_ledgers,
        "creative_director_context": creative_ctx.model_dump(mode="json"),
        "story_memory": dict(
            episode.story_projection.memory_json if episode.story_projection else {}
        ),
        "episode_bible": bounded_bible,
        "valid_speakers": tuple(valid_speakers),
        "authored_dialogue_lines": tuple(authored_dialogue_lines),
        "speech_requirement": (
            resolve_packet_speech_authority(
                current_beat,
                authored_dialogue_lines=tuple(authored_dialogue_lines),
            ).model_dump(mode="json")
            if current_beat is not None
            else {"speech_requirement": "OPTIONAL", "source": "NO_BEAT", "version": 1}
        ),
        "production_constraints": production_constraints,
        "reference_preset_summary": preset_summary,
        "workflow_role": workflow_role,
        "creative_context_provenance": provenance,
        "pacing": pacing,
        "episode_runtime_plan": pacing,
        "current_temporal_authority": current_temporal_state,
        "scene_transition_authority": scene_transition_authority,
        "scene_transition_provenance": scene_transition_provenance,
        "future_lighting_arc": future_arc,
        "authority_manifest": _authority_manifest(authority_sections),
        "story_authority": story_authority,
        "beat_execution_plan": beat_execution_plan,
        "clip_planning_envelope": planning_envelope,
        "speech_production_envelope": speech_envelope,
    }


def _duration(clip: Any) -> float:
    candidate = clip.canonical_candidate
    metadata = candidate.output_metadata_json if candidate else {}
    return float(metadata.get("media_duration_sec", 0) or 0)


def _effective_style(episode: Episode) -> str | None:
    settings_sources = (
        episode.settings_json or {},
        episode.project.settings_json or {},
        episode.bible_json or {},
    )
    for settings in settings_sources:
        for key in ("visual_style", "style"):
            value = settings.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _act(item: Any) -> dict[str, Any] | None:
    return (
        {
            "id": str(item.id),
            "sequence_number": item.sequence_number,
            "title": item.title,
            "purpose": item.purpose,
            "dramatic_function": item.dramatic_function,
            "target_runtime_sec": item.target_runtime_sec,
            "notes": item.notes,
            "transition": dict(getattr(item, "transition_json", None) or {}),
        }
        if item
        else None
    )


def _scene(item: Any) -> dict[str, Any] | None:
    return (
        {
            "id": str(item.id),
            "title": item.title,
            "location": item.location,
            "purpose": item.purpose,
            "goal": item.goal,
            "conflict": item.conflict,
            "participants": list(item.participants_json or []),
            "target_runtime_sec": item.target_runtime_sec,
            "estimated_clip_budget": item.estimated_clip_budget,
            "entry_transition": item.entry_transition,
            "exit_transition": item.exit_transition,
            "notes": item.notes,
        }
        if item
        else None
    )


def _beat(item: Any) -> dict[str, Any] | None:
    raw_events = list(item.required_events_json or []) if item else []
    structured_events = [
        {
            "event_id": event.event_key,
            "sequence_number": event.sequence_number,
            "title": event.title,
            "description": event.description or event.title,
        }
        for event in getattr(item, "events", ())
        if getattr(event, "is_active", True)
    ] if item else []
    event_records = structured_events or list(normalize_beat_events(raw_events))
    return (
        {
            "id": str(item.id),
            "title": item.title,
            "objective": item.objective,
            "trigger": item.trigger,
            "required_events": [str(event["title"]) for event in event_records],
            "required_event_records": event_records,
            "emotional_change": dict(item.emotional_change_json or {}),
            "character_change": item.character_change,
            "next_story_pressure": item.next_story_pressure,
            "min_clip_budget": item.min_clip_budget,
            "target_clip_budget": item.target_clip_budget,
            "max_clip_budget": item.max_clip_budget,
            "exit_condition": item.exit_condition,
            "dialogue_intent": item.dialogue_intent,
            "speech_requirement": resolve_packet_speech_authority(item).model_dump(mode="json"),
            "visual_intent": item.visual_intent,
            "notes": item.notes,
        }
        if item
        else None
    )
