"""Deterministic conversion of a validated ClipSpec ending into evidence."""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.production.speaker_binding import (
    build_identity_resolution_map,
    canonical_character_identity,
    resolve_character_identity,
)


class EndingStateProvenance(StrEnum):
    """Where a projected ending-state fact actually came from.

    LF2-R4T-F15-G: Candidate approval proves the rendered Candidate is
    accepted as canonical -- it does NOT prove every Planner-predicted field
    (mouth_state, speech_state, camera_state, spatial_state, gaze, pose,
    speaker_boundary) literally occurred. Only tag HUMAN_CONFIRMED where an
    explicit review receipt/evidence supports the specific fact; a bare
    ``ending_confirmation == "MATCHES_PLANNED"`` approval keeps the fact
    PLANNED, never promotes it.
    """

    PLANNED = "PLANNED"
    OBSERVED = "OBSERVED"
    HUMAN_CONFIRMED = "HUMAN_CONFIRMED"
    LEGACY_UNRESOLVED = "LEGACY_UNRESOLVED"


# Fields that carry disputable speaker/mouth authority. On a genuine
# contradiction these are stripped to UNKNOWN -- never resolved to whichever
# side "sounds safer" (see resolve_continuation_ending_projection).
_DISPUTED_BOUNDARY_FIELDS = (
    "first_speaker",
    "last_speaker",
    "active_speaker_at_boundary",
    "silent_tail_seconds",
    "all_mouths_closed_at_boundary",
)
_DISPUTED_CHARACTER_STATE_FIELDS = ("speech_state", "mouth_state")


def resolve_continuation_ending_projection(
    raw_ending_state: dict[str, Any],
    *,
    dialogue_turns: Iterable[dict[str, Any]] = (),
    speech_mode: str = "SILENT",
    bindings: Iterable[Any] = (),
    source_provenance: EndingStateProvenance = EndingStateProvenance.PLANNED,
) -> tuple[dict[str, Any], EndingStateProvenance]:
    """Normalize a raw actual/planned/expected ending dict for downstream use.

    Runs the (namespace-fixed) ``validate_ending_state_consistency`` against
    ``raw_ending_state``. When clean, returns it unchanged with
    ``source_provenance`` (the caller already knows whether this came from a
    planned projection, a reliable machine observation, or an explicit human
    receipt -- this function only vets internal consistency, it does not
    invent provenance).

    When contradictory (e.g. Clip 12's stored "both mouths closed" prose next
    to Luca's "speaking/mouth open" character state), the result is
    conservative: disputed speaker/mouth authority is removed -- marked
    unknown, never resolved to whichever side looks safer -- while
    environment/identity/prop/motion facts survive untouched. Tagged
    ``LEGACY_UNRESOLVED`` regardless of ``source_provenance`` because the
    input itself is not usable as stated. Historical rows are never
    mutated by this function; it only shapes what a caller consumes at
    runtime (e.g. the next Clip's compile input).
    """
    from h3_studio.production.ending_consistency import validate_ending_state_consistency

    errors = validate_ending_state_consistency(
        speech_mode=speech_mode,
        dialogue_turns=list(dialogue_turns),
        ending_state=raw_ending_state,
        bindings=bindings,
    )
    if not errors:
        return dict(raw_ending_state), source_provenance

    projected = dict(raw_ending_state)
    boundary = dict(projected.get("speaker_boundary") or {})
    for field in _DISPUTED_BOUNDARY_FIELDS:
        boundary[field] = None
    boundary["resolution"] = "UNKNOWN_CONTRADICTORY_HISTORICAL_STATE"
    projected["speaker_boundary"] = boundary

    character_states = projected.get("character_states")
    if isinstance(character_states, dict):
        projected["character_states"] = {
            key: (
                {
                    field: value
                    for field, value in state.items()
                    if field not in _DISPUTED_CHARACTER_STATE_FIELDS
                }
                if isinstance(state, dict)
                else state
            )
            for key, state in character_states.items()
        }
    projected["_ending_consistency_errors"] = errors
    return projected, EndingStateProvenance.LEGACY_UNRESOLVED


def validate_planned_ending_state(spec: ClipSpec, packet: StoryPacket | None = None) -> list[str]:
    """Return render-blocking omissions in the pre-render ending contract."""
    ending = spec.planned_ending_state
    if ending is None:
        return ["ENDING_STRUCTURE_INCOMPLETE: planned ending is missing"]
    errors: list[str] = []
    if not ending.description.strip():
        errors.append("ENDING_STRUCTURE_INCOMPLETE: description is missing")
    if not ending.character_states:
        errors.append("ENDING_STRUCTURE_INCOMPLETE: character states are missing")
    if not ending.camera_state:
        errors.append("ENDING_STRUCTURE_INCOMPLETE: camera state is missing")
    if not ending.story_state:
        errors.append("ENDING_STRUCTURE_INCOMPLETE: story state is missing")
    if not ending.speaker_boundary:
        errors.append("ENDING_STRUCTURE_INCOMPLETE: speaker boundary is missing")
    if packet is not None and packet.current_temporal_authority and not ending.environment_state:
        errors.append("ENDING_STRUCTURE_INCOMPLETE: environment state is missing")
    return errors


def build_planned_ending_state(
    spec: ClipSpec,
    packet: StoryPacket | None = None,
) -> dict[str, Any]:
    """Return complete planned ending evidence without inventing authority."""
    if spec.planned_ending_state is not None:
        return spec.planned_ending_state.model_dump(mode="json")

    temporal = {}
    story_state: dict[str, Any] = {
        "purpose": spec.purpose,
        "expected_ending": spec.ending_state,
        "beat_events_proposed": list(spec.beat_events_advanced),
    }
    if packet is not None:
        envelope = packet.clip_planning_envelope
        temporal = dict(envelope.get("current_temporal_state") or {})
        story_state.update(
            {
                "act_id": envelope.get("act_id"),
                "scene_id": envelope.get("scene_id"),
                "beat_id": envelope.get("beat_id"),
            }
        )

    # LF2-R4T-F14-B2: keyed by canonical_character_identity (Entity/Character
    # identity), not binding.speaker_key (the Speaker.key voice/reference-
    # ROUTING identity, e.g. "s1"/"s2" in real production, a different
    # namespace canonical StoryLedger identity must never use).
    character_states = {
        canonical_character_identity(binding): {
            "subject_index": binding.subject_index,
            "character_label": binding.character_label,
            "motion_state": "as described by the validated ClipSpec",
            "speech_state": (
                "speaking at the clip boundary"
                if binding.speaker_key == spec.last_speaker and spec.silent_tail_seconds <= 0
                else "silent at the clip boundary"
            ),
            "mouth_state": (
                "open/articulating at the clip boundary"
                if binding.speaker_key == spec.last_speaker and spec.silent_tail_seconds <= 0
                else "closed at the clip boundary"
            ),
        }
        for binding in spec.bindings
    }
    return {
        "description": spec.ending_state,
        "character_states": character_states,
        "environment_state": temporal,
        "camera_state": {"description": spec.camera},
        "story_state": story_state,
        "continuity_notes": spec.continuity,
        "speaker_boundary": {
            "first_speaker": spec.first_speaker,
            "last_speaker": spec.last_speaker,
            "active_speaker_at_boundary": (
                spec.last_speaker if spec.dialogue_turns and spec.silent_tail_seconds <= 0 else None
            ),
            "silent_tail_seconds": spec.silent_tail_seconds,
            "all_mouths_closed_at_boundary": not bool(
                spec.dialogue_turns and spec.silent_tail_seconds <= 0
            ),
        },
    }


def ensure_planned_ending_state(
    spec: ClipSpec,
    packet: StoryPacket | None = None,
) -> ClipSpec:
    """Attach deterministic continuity defaults without overwriting LLM data."""
    if spec.planned_ending_state is None:
        derived = build_planned_ending_state(spec, packet)
        from h3_studio.planning.schemas import PlannedEndingState

        return spec.model_copy(
            update={"planned_ending_state": PlannedEndingState.model_validate(derived)}
        )

    # build_planned_ending_state intentionally returns an existing structured
    # ending unchanged.  For normalization we also need the deterministic
    # defaults, so derive them from the same ClipSpec with the optional model
    # object temporarily removed.
    derived = build_planned_ending_state(
        spec.model_copy(update={"planned_ending_state": None}), packet
    )
    existing = spec.planned_ending_state.model_dump(mode="json")
    for key in ("character_states", "environment_state", "camera_state", "story_state"):
        current = existing.get(key)
        fallback = derived.get(key)
        if isinstance(current, dict) and isinstance(fallback, dict):
            # Some local models emit the optional structured ending object but
            # leave individual sections empty.  Empty model values must not
            # erase deterministic continuity defaults from the current packet.
            existing[key] = {
                **fallback,
                **{
                    name: value
                    for name, value in current.items()
                    if value not in (None, "", {}, [])
                },
            }
    for key in ("description", "continuity_notes", "speaker_boundary"):
        if not existing.get(key):
            existing[key] = derived.get(key)
    from h3_studio.planning.schemas import PlannedEndingState

    return spec.model_copy(
        update={"planned_ending_state": PlannedEndingState.model_validate(existing)}
    )


def build_segment_expected_ending_state(
    turns: Iterable[dict[str, Any]],
    *,
    is_final_segment: bool,
    bindings: Iterable[Any] = (),
) -> dict[str, Any]:
    """Derive a fresh expected-ending projection scoped to THIS production
    segment's own turns.

    LF2-R4T-F15-G: ``materialize_next_continuation_clip`` previously copied
    ``current_clip.expected_ending_state_json`` verbatim onto every
    downstream Clip regardless of what the new segment actually contains --
    a stale-derived-state hazard (sections 6/13 of the repair brief). This
    function derives first/last speaker, active-speaker-at-boundary, and
    mouth closure fresh from the segment's own turns every time. A
    non-final segment always hands off cleanly (no one is mid-utterance at
    its boundary -- the next segment picks up cleanly); only a genuine
    final segment may end with an active, still-speaking character.
    """
    turns = tuple(turns)
    if not turns:
        return {
            "description": "Silent continuation segment.",
            "character_states": {},
            "speaker_boundary": {
                "first_speaker": None,
                "last_speaker": None,
                "active_speaker_at_boundary": None,
                "silent_tail_seconds": 0.0,
                "all_mouths_closed_at_boundary": True,
            },
        }

    first_speaker = turns[0].get("speaker_key")
    last_speaker = turns[-1].get("speaker_key")
    active_speaker = last_speaker if is_final_segment else None
    by_raw, _by_index = build_identity_resolution_map(bindings) if bindings else ({}, {})

    speaker_keys = [key for key in dict.fromkeys(turn.get("speaker_key") for turn in turns) if key]
    character_states: dict[str, Any] = {}
    for speaker_key in speaker_keys:
        identity = resolve_character_identity(speaker_key, by_raw, {}) if by_raw else None
        state_key = identity or speaker_key
        is_active = is_final_segment and speaker_key == last_speaker
        character_states[state_key] = {
            "speech_state": (
                "speaking at the segment boundary" if is_active else "silent at the segment boundary"
            ),
            "mouth_state": (
                "open/articulating at the segment boundary"
                if is_active
                else "closed at the segment boundary"
            ),
        }

    return {
        "description": (
            f"Segment ends after {last_speaker}'s line."
            if is_final_segment
            else f"Segment hands off after {last_speaker}'s line; the continuation resumes in the next segment."
        ),
        "character_states": character_states,
        "speaker_boundary": {
            "first_speaker": first_speaker,
            "last_speaker": last_speaker,
            "active_speaker_at_boundary": active_speaker,
            "silent_tail_seconds": 0.0 if is_final_segment else 0.35,
            "all_mouths_closed_at_boundary": not is_final_segment,
        },
    }
