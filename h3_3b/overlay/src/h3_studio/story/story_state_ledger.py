"""F8 Section 15 — Normalized authority for current accepted story state.

These ledger models are generic (no Luca/Alberto hardcoding).
They are updated ONLY by approved actual evidence; LLM proposals cannot
write authority directly.

Historical Candidates may return ``legacy_evidence_unavailable`` rather than
fabricated evidence.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.domain.enums import StoryLedgerKind


class CharacterStateLedger(BaseModel):
    """Accepted state for one entity/character after a Clip is approved."""

    model_config = ConfigDict(extra="forbid")

    entity_key: str = Field(min_length=1)
    episode_id: str
    clip_index: int = Field(ge=1)
    candidate_id: str

    # Location / spatial
    location: str = ""
    location_detail: str = ""

    # Motion / pose
    pose: str = ""
    motion: str = ""
    facing: str = ""
    gaze: str = ""

    # Emotional / knowledge
    emotional_state: str = ""
    knowledge: list[str] = Field(default_factory=list)

    # Props held
    held_props: list[str] = Field(default_factory=list)

    # Speaker boundary (was this entity speaking at the end of the Clip?)
    speaker_boundary: bool | None = None

    # Provenance
    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED"
    confirmed_at: str | None = None
    source_evidence: dict[str, Any] = Field(default_factory=dict)
    legacy_evidence_unavailable: bool = False

    @property
    def kind(self) -> StoryLedgerKind:
        return StoryLedgerKind.CHARACTER_STATE


class RelationshipStateLedger(BaseModel):
    """Accepted relationship state between two entities after a Clip is approved.

    Forbidden regression: a ledger may not be updated to a less-close state
    without explicit human-confirmed evidence.
    """

    model_config = ConfigDict(extra="forbid")

    entity_a: str = Field(min_length=1)
    entity_b: str = Field(min_length=1)
    episode_id: str
    clip_index: int = Field(ge=1)
    candidate_id: str

    closeness: str = ""               # e.g. "acquaintances", "friends", "estranged"
    emotional_distance: str = ""      # e.g. "warm", "tense", "cold"
    trust: str = ""                   # e.g. "high", "fragile", "broken"
    current_tension: str = ""         # specific unresolved issue if any
    unspoken_issue: str = ""          # latent conflict not yet articulated
    last_confirmed_change: str = ""   # what changed in the last confirmed Clip
    current_bid: str = ""             # current relational bid, if any
    forbidden_regression: list[str] = Field(default_factory=list)  # states that cannot revert

    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED"
    confirmed_at: str | None = None
    source_evidence: dict[str, Any] = Field(default_factory=dict)
    legacy_evidence_unavailable: bool = False

    @property
    def kind(self) -> StoryLedgerKind:
        return StoryLedgerKind.RELATIONSHIP_STATE


class PropStateLedger(BaseModel):
    """Accepted prop state after a Clip is approved."""

    model_config = ConfigDict(extra="forbid")

    prop_key: str = Field(min_length=1)
    episode_id: str
    clip_index: int = Field(ge=1)
    candidate_id: str

    owner_entity_key: str | None = None
    holder_entity_key: str | None = None
    location: str = ""
    established_state: str = ""
    notes: str = ""

    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED"
    confirmed_at: str | None = None
    source_evidence: dict[str, Any] = Field(default_factory=dict)
    legacy_evidence_unavailable: bool = False

    @property
    def kind(self) -> StoryLedgerKind:
        return StoryLedgerKind.PROP_STATE


class SceneTemporalStateLedger(BaseModel):
    """Accepted scene/temporal context after a Clip is approved."""

    model_config = ConfigDict(extra="forbid")

    episode_id: str
    clip_index: int = Field(ge=1)
    candidate_id: str
    scene_id: str | None = None

    time_of_day: str = ""             # e.g. "late afternoon", "golden hour"
    lighting_phase: str = ""          # e.g. "magic hour", "dusk", "artificial"
    weather: str = ""
    location: str = ""
    location_detail: str = ""
    transition_authorized: bool = False
    transition_type: str = ""         # e.g. "cut", "time-skip", "dissolve"

    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED"
    confirmed_at: str | None = None
    source_evidence: dict[str, Any] = Field(default_factory=dict)
    legacy_evidence_unavailable: bool = False

    @property
    def kind(self) -> StoryLedgerKind:
        return StoryLedgerKind.SCENE_TEMPORAL_STATE


# ---------------------------------------------------------------------------
# Ledger snapshot helpers
# ---------------------------------------------------------------------------


def build_character_ledger_from_ending(
    *,
    entity_key: str,
    episode_id: str,
    clip_index: int,
    candidate_id: str,
    actual_ending_state: dict[str, Any],
    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED",
    confirmed_at: str | None = None,
) -> CharacterStateLedger:
    """Extract a CharacterStateLedger from an actual_ending_state dict.

    This is a best-effort extraction; fields not present in the ending state
    are left empty rather than fabricated.
    """
    char_states = actual_ending_state.get("character_states") or {}
    # Try by entity key, then by any key if only one character is present.
    char_data: dict[str, Any] = {}
    if entity_key in char_states:
        char_data = dict(char_states[entity_key])
    elif len(char_states) == 1:
        char_data = dict(next(iter(char_states.values())))

    speaker_boundary_raw = (actual_ending_state.get("speaker_boundary") or {})
    is_speaking = None
    if isinstance(speaker_boundary_raw, dict):
        is_speaking = speaker_boundary_raw.get(entity_key)
        if is_speaking is None and len(speaker_boundary_raw) == 1:
            is_speaking = next(iter(speaker_boundary_raw.values()))

    return CharacterStateLedger(
        entity_key=entity_key,
        episode_id=episode_id,
        clip_index=clip_index,
        candidate_id=candidate_id,
        location=str(actual_ending_state.get("location") or ""),
        pose=str(char_data.get("pose") or ""),
        motion=str(char_data.get("motion") or ""),
        facing=str(char_data.get("facing") or ""),
        gaze=str(char_data.get("gaze") or ""),
        emotional_state=str(char_data.get("expression") or char_data.get("emotional_state") or ""),
        # LF2-R4T-F14-B3-2: previously always empty -- no producer ever set
        # this key (F14-A/B2 traced finding). Now populated when the
        # approval's confirmed_memory_deltas include a ConfirmedKnowledgeDelta
        # for this entity (see production/memory_delta_approval.py); still
        # additive and empty by default for every other approval path. Never
        # touches the separate motion_state/speech_state/mouth_state
        # continuity vocabulary (F14-B2: a deliberately different concern).
        knowledge=list(char_data.get("knowledge") or []),
        speaker_boundary=bool(is_speaking) if is_speaking is not None else None,
        confirmation_mode=confirmation_mode,
        confirmed_at=confirmed_at,
        source_evidence={"raw_ending_state": actual_ending_state},
    )


def build_character_ledgers_from_ending(
    *,
    episode_id: str,
    clip_index: int,
    candidate_id: str,
    actual_ending_state: dict[str, Any],
    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED",
    confirmed_at: str | None = None,
) -> list[CharacterStateLedger]:
    """Build one CharacterStateLedger per entity present in actual ending
    evidence. Only approved actual evidence reaches this function."""
    char_states = actual_ending_state.get("character_states") or {}
    if not isinstance(char_states, dict):
        return []
    return [
        build_character_ledger_from_ending(
            entity_key=str(entity_key),
            episode_id=episode_id,
            clip_index=clip_index,
            candidate_id=candidate_id,
            actual_ending_state=actual_ending_state,
            confirmation_mode=confirmation_mode,
            confirmed_at=confirmed_at,
        )
        for entity_key in char_states
    ]


def build_relationship_ledgers_from_ending(
    *,
    episode_id: str,
    clip_index: int,
    candidate_id: str,
    actual_ending_state: dict[str, Any],
    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED",
    confirmed_at: str | None = None,
) -> list[RelationshipStateLedger]:
    """Build RelationshipStateLedger entries strictly from explicit structured
    evidence (``actual_ending_state["relationship_states"]``, a list of dicts
    with ``entity_a``/``entity_b`` and the relationship fields). Never
    inferred from LLM-proposed ``relationship_change`` text — that remains a
    proposal, not confirmed authority, until upstream evidence is structured.
    """
    raw = actual_ending_state.get("relationship_states")
    if not isinstance(raw, list):
        return []
    ledgers: list[RelationshipStateLedger] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("entity_a") or not item.get("entity_b"):
            continue
        ledgers.append(
            RelationshipStateLedger(
                entity_a=str(item["entity_a"]),
                entity_b=str(item["entity_b"]),
                episode_id=episode_id,
                clip_index=clip_index,
                candidate_id=candidate_id,
                closeness=str(item.get("closeness") or ""),
                emotional_distance=str(item.get("emotional_distance") or ""),
                trust=str(item.get("trust") or ""),
                current_tension=str(item.get("current_tension") or ""),
                unspoken_issue=str(item.get("unspoken_issue") or ""),
                last_confirmed_change=str(item.get("last_confirmed_change") or ""),
                current_bid=str(item.get("current_bid") or ""),
                forbidden_regression=list(item.get("forbidden_regression") or []),
                confirmation_mode=confirmation_mode,
                confirmed_at=confirmed_at,
                source_evidence={"raw_relationship_state": item},
            )
        )
    return ledgers


def build_prop_ledgers_from_ending(
    *,
    episode_id: str,
    clip_index: int,
    candidate_id: str,
    actual_ending_state: dict[str, Any],
    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED",
    confirmed_at: str | None = None,
) -> list[PropStateLedger]:
    """Build PropStateLedger entries strictly from explicit structured
    evidence (``actual_ending_state["prop_states"]``)."""
    raw = actual_ending_state.get("prop_states")
    if not isinstance(raw, list):
        return []
    ledgers: list[PropStateLedger] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("prop_key"):
            continue
        ledgers.append(
            PropStateLedger(
                prop_key=str(item["prop_key"]),
                episode_id=episode_id,
                clip_index=clip_index,
                candidate_id=candidate_id,
                owner_entity_key=item.get("owner_entity_key"),
                holder_entity_key=item.get("holder_entity_key"),
                location=str(item.get("location") or ""),
                established_state=str(item.get("established_state") or ""),
                notes=str(item.get("notes") or ""),
                confirmation_mode=confirmation_mode,
                confirmed_at=confirmed_at,
                source_evidence={"raw_prop_state": item},
            )
        )
    return ledgers


def build_scene_temporal_ledger_from_ending(
    *,
    episode_id: str,
    clip_index: int,
    candidate_id: str,
    actual_ending_state: dict[str, Any],
    scene_id: str | None = None,
    confirmation_mode: str = "HUMAN_CONFIRMED_RENDERED",
    confirmed_at: str | None = None,
) -> SceneTemporalStateLedger:
    """Extract a SceneTemporalStateLedger from an actual_ending_state dict."""
    env = actual_ending_state.get("environment_state") or {}
    return SceneTemporalStateLedger(
        episode_id=episode_id,
        clip_index=clip_index,
        candidate_id=candidate_id,
        scene_id=scene_id,
        time_of_day=str(env.get("time_of_day") or ""),
        lighting_phase=str(env.get("lighting_phase") or env.get("lighting") or ""),
        weather=str(env.get("weather") or ""),
        location=str(actual_ending_state.get("location") or ""),
        confirmation_mode=confirmation_mode,
        confirmed_at=confirmed_at,
        source_evidence={"raw_ending_state": actual_ending_state},
    )
