from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from h3_studio.domain.enums import StoryActorType, StoryChangeDimension, StoryEventType

# LF2-R4T-F14-B3-1: mirrors production/speaker_binding.py's
# _LOCAL_SUBJECT_LABEL_RE (not imported directly -- the story schema layer
# stays decoupled from the production/reference-authority package). Used
# only as a cheap, context-free guard: a real backend Entity.key lookup
# against locked reference authority is a B3-2 concern (needs a live
# Candidate/session); this regex only rejects the SHAPE of a routing-only
# local label ("s1", "S2", "subject_3", "(s4)") before it can ever be typed
# in as canonical entity identity.
_LOCAL_SUBJECT_LABEL_RE = re.compile(r"^\(?s(?:ubject)?[\s_-]?(\d+)\)?$", re.IGNORECASE)


def _reject_local_subject_label(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("entity identity must not be blank")
    if _LOCAL_SUBJECT_LABEL_RE.match(stripped):
        raise ValueError(
            f"{value!r} looks like a local model-facing subject label (e.g. speaker_key "
            "routing identity), not a stable Character/Entity.key -- resolve it through "
            "F14-B2's canonical_character_identity before it reaches confirmed evidence"
        )
    return stripped


def _normalize_related_entity_keys(value: tuple[str, ...] | None) -> tuple[str, ...] | None:
    """Validate canonical relevance scope without treating it as story truth.

    ``None`` deliberately means no scope was recorded. That keeps historical
    memory records backward compatible: they retain their existing inclusive
    planner-projection behavior. A present scope must contain stable entity
    identity, never model-facing subject/speaker/slot labels.
    """
    if value is None:
        return None
    normalized = tuple(_reject_local_subject_label(item) for item in value)
    if len({item.casefold() for item in normalized}) != len(normalized):
        raise ValueError("related_entity_keys must not contain duplicate entity identities")
    return normalized


class MainPlot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    initial_goal: str = Field(min_length=1)
    main_obstacle: str = Field(min_length=1)
    stakes: str = Field(min_length=1)
    resolution: str = Field(min_length=1)


class CharacterCreativeProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    core_desire: str = ""
    immediate_want: str = ""
    deeper_need: str = ""
    fear: str = ""
    insecurity: str = ""
    false_belief: str = ""
    contradiction: str = ""
    emotional_baseline: str = ""
    current_arc_stage: str = ""
    speech_style: str = ""
    vocabulary_style: str = ""
    speech_rhythm: str = ""
    humor_style: str = ""
    physical_acting_habits: str = ""
    gesture_tendencies: str = ""
    conflict_behavior: str = ""
    vulnerability_behavior: str = ""
    forbidden_behavior: str = ""
    known_facts: tuple[str, ...] = ()
    unknown_facts: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()


class RelationshipDynamic(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    character_a: str
    character_b: str
    relationship_state: str = ""
    current_tension: str = ""
    trust_level: str = ""
    unresolved_issue: str = ""
    initiative_balance: str = ""
    affection_style: str = ""
    conflict_style: str = ""
    character_a_wants_from_b: str = ""
    character_b_wants_from_a: str = ""
    unspoken_issue: str = ""
    relationship_subtext: str = ""
    desired_relationship_direction: str = ""


class WorldCreativeBible(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    physical_rules: str = ""
    world_rules: str = ""
    location_identity: str = ""
    time_of_day_progression: str = ""
    weather_constraints: str = ""
    environment_continuity: str = ""
    prop_geography_rules: str = ""
    forbidden_setting_drift: str = ""


class DirectingLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    visual_grammar: str = ""
    camera_grammar: str = ""
    preferred_shot_progression: str = ""
    camera_movement_style: str = ""
    framing_priorities: str = ""
    reaction_shot_philosophy: str = ""
    performance_emphasis: str = ""
    staging_philosophy: str = ""
    transition_language: str = ""
    editing_rhythm: str = ""
    silence_policy: str = ""


class AudioLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dialogue_priority: str = ""
    ambience_philosophy: str = ""
    environmental_sound_language: str = ""
    silence_usage: str = ""
    music_policy: str = ""
    emotional_audio_arc: str = ""
    speaker_handoff_audio_policy: str = ""


class CreativeDirectorContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = "1.0"
    characters: dict[str, CharacterCreativeProfile] = Field(default_factory=dict)
    relationships: tuple[RelationshipDynamic, ...] = ()
    world: WorldCreativeBible = Field(default_factory=WorldCreativeBible)
    directing: DirectingLanguage = Field(default_factory=DirectingLanguage)
    audio: AudioLanguage = Field(default_factory=AudioLanguage)


class EpisodeBible(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1)
    target_runtime_sec: int = Field(gt=0)
    genre: tuple[str, ...] = ()
    tone: tuple[str, ...] = ()
    premise: str = Field(min_length=1)
    theme: str = Field(min_length=1)
    central_question: str = Field(min_length=1)
    main_plot: MainPlot
    character_arcs: dict[str, Any] | tuple[dict[str, Any], ...] = Field(default_factory=dict)
    opening_state: str = Field(min_length=1)
    ending_state: str = Field(min_length=1)
    hard_story_rules: tuple[str, ...] = ()
    important_props: dict[str, Any] | tuple[dict[str, Any], ...] = Field(default_factory=dict)
    recurring_motifs: tuple[str, ...] = ()
    planned_callbacks: tuple[dict[str, Any], ...] = ()
    creative_director_context: CreativeDirectorContext = Field(
        default_factory=CreativeDirectorContext
    )

    @field_validator(
        "title",
        "premise",
        "theme",
        "central_question",
        "opening_state",
        "ending_state",
    )
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("text must not be blank")
        return value


class MainPlotDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initial_goal: str = ""
    main_obstacle: str = ""
    stakes: str = ""
    resolution: str = ""


class EpisodeBibleDraft(BaseModel):
    """Saveable authoring draft; strict EpisodeBible validation gates planning."""

    model_config = ConfigDict(extra="forbid")

    title: str = ""
    target_runtime_sec: int = Field(default=600, gt=0)
    genre: list[str] = Field(default_factory=list)
    tone: list[str] = Field(default_factory=list)
    premise: str = ""
    theme: str = ""
    central_question: str = ""
    main_plot: MainPlotDraft = Field(default_factory=MainPlotDraft)
    character_arcs: list[dict[str, Any]] = Field(default_factory=list)
    opening_state: str = ""
    ending_state: str = ""
    hard_story_rules: list[str] = Field(default_factory=list)
    important_props: list[dict[str, Any]] = Field(default_factory=list)
    recurring_motifs: list[str] = Field(default_factory=list)
    planned_callbacks: list[dict[str, Any]] = Field(default_factory=list)
    creative_director_context: CreativeDirectorContext = Field(
        default_factory=CreativeDirectorContext
    )


class EpisodeBibleValidation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ready_for_planning: bool
    errors: tuple[str, ...] = ()


class UnresolvedThread(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    thread_id: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    status: Literal["OPEN", "DEVELOPING", "RESOLVED"] = "OPEN"
    introduced_clip_index: int = Field(ge=1)
    priority: Literal["LOW", "MEDIUM", "HIGH"] = "MEDIUM"
    deadline_act: int | None = Field(default=None, ge=1)
    current_state: str = Field(min_length=1)
    # Q1: optional reviewer-confirmed relevance scope. None preserves the
    # legacy inclusive projection rule; it is not a world-truth assertion.
    related_entity_keys: tuple[str, ...] | None = Field(default=None, min_length=1, max_length=16)

    @field_validator("related_entity_keys")
    @classmethod
    def validate_related_entity_keys(
        cls, value: tuple[str, ...] | None
    ) -> tuple[str, ...] | None:
        return _normalize_related_entity_keys(value)


class StoryMemory(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    established_facts: tuple[dict[str, Any], ...] = ()
    unresolved_threads: tuple[UnresolvedThread, ...] = ()
    character_knowledge: dict[str, Any] = Field(default_factory=dict)
    relationship_state: dict[str, Any] = Field(default_factory=dict)
    callbacks: tuple[dict[str, Any], ...] = ()
    important_props: dict[str, Any] = Field(default_factory=dict)
    promises_and_commitments: tuple[dict[str, Any], ...] = ()
    locations_visited: tuple[str, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_memory_shapes(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        if "promises_and_commitments" not in normalized and "promises" in normalized:
            normalized["promises_and_commitments"] = normalized.pop("promises")
        for field in ("relationship_state", "important_props"):
            current = normalized.get(field)
            if isinstance(current, list):
                converted: dict[str, Any] = {}
                for index, item in enumerate(current):
                    if not isinstance(item, dict):
                        continue
                    if field == "relationship_state":
                        key = f"{item.get('entity_a', '')}::{item.get('entity_b', '')}"
                    else:
                        key = str(item.get("prop", ""))
                    converted[key or str(index)] = dict(item)
                normalized[field] = converted
        return normalized


class StoryClockSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    story_elapsed_sec: float = Field(default=0, ge=0)
    accepted_media_runtime_sec: float = Field(default=0, ge=0)
    estimated_media_runtime_sec: float = Field(default=0, ge=0)
    current_act_id: str | None = None
    current_scene_id: str | None = None
    current_beat_id: str | None = None
    last_accepted_clip_index: int | None = Field(default=None, ge=1)
    last_duration_source: Literal["MEDIA_METADATA", "WORKFLOW_ESTIMATE", "NONE"] = "NONE"


class PacingReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["PASS", "WARNING", "BLOCKED"]
    codes: tuple[str, ...] = ()
    metrics: dict[str, float] = Field(default_factory=dict)
    reasons: tuple[str, ...] = ()
    recommended_action: str = Field(min_length=1)


class StoryEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: StoryEventType
    aggregate_type: str = Field(min_length=1)
    aggregate_id: str = Field(min_length=1)
    actor_type: StoryActorType
    actor_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str | None = None
    idempotency_key: str | None = None
    schema_version: int = Field(default=1, ge=1)


_EvidenceSource = Literal["DIALOGUE_TURN", "APPROVED_ACTION", "ACTUAL_ENDING", "REVIEWER_CONFIRMATION"]
# ConfirmedWorldFactDelta uses a narrower, stronger-authority evidence set --
# no DIALOGUE_TURN, no generic REVIEWER_CONFIRMATION. A character's dialogue
# claim alone can never establish objective world truth (LF2-R4T-F14-B3
# authorization sec. 5/12); REVIEWER_CONFIRMATION is excluded too because it
# does not by itself distinguish "confirming a dialogue claim happened" from
# a genuine world-authority judgment -- WORLD_AUTHORITY_OVERRIDE is the
# explicit, auditable admission required for that judgment call.
_WorldFactEvidenceSource = Literal["APPROVED_ACTION", "ACTUAL_ENDING", "WORLD_AUTHORITY_OVERRIDE"]


def _validate_evidence_shape(
    evidence_source: str, evidence_dialogue_turn_order: int | None
) -> None:
    if evidence_source == "DIALOGUE_TURN" and evidence_dialogue_turn_order is None:
        raise ValueError("DIALOGUE_TURN evidence requires evidence_dialogue_turn_order")
    if evidence_source != "DIALOGUE_TURN" and evidence_dialogue_turn_order is not None:
        raise ValueError("evidence_dialogue_turn_order is only meaningful for DIALOGUE_TURN evidence")


def _validate_create_update_retract_shape(
    operation: str, target_stable_id: str | None, allow_retract: bool = True
) -> None:
    valid_ops = {"CREATE", "UPDATE", "RETRACT"} if allow_retract else {"CREATE", "UPDATE"}
    if operation not in valid_ops:
        raise ValueError(f"unsupported operation {operation!r}")
    if operation == "CREATE" and target_stable_id is not None:
        raise ValueError("CREATE must not reference an existing target_stable_id -- identity is backend-generated")
    if operation != "CREATE" and not target_stable_id:
        raise ValueError(f"{operation} requires target_stable_id, referencing the item created earlier")


class ConfirmedKnowledgeDelta(BaseModel):
    """Character epistemic state ONLY -- what THIS Character now knows or
    believes. Structurally cannot write StoryMemory.established_facts (see
    ConfirmedWorldFactDelta): there is no field here that a merge function
    could route there, by construction, not by convention alone."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["KNOWLEDGE_DELTA"] = "KNOWLEDGE_DELTA"
    operation: Literal["CREATE", "UPDATE", "RETRACT"]
    target_stable_id: str | None = None
    entity_key: str = Field(min_length=1)
    epistemic_status: Literal["KNOWS_TRUE", "WAS_TOLD", "BELIEVES", "MISTAKEN"]
    fact_summary: str = Field(min_length=1, max_length=200)
    evidence_source: _EvidenceSource
    evidence_detail: str = Field(min_length=1, max_length=300)
    evidence_dialogue_turn_order: int | None = None

    @field_validator("entity_key")
    @classmethod
    def validate_entity_key(cls, value: str) -> str:
        return _reject_local_subject_label(value)

    @model_validator(mode="after")
    def validate_shape(self) -> ConfirmedKnowledgeDelta:
        _validate_create_update_retract_shape(self.operation, self.target_stable_id)
        _validate_evidence_shape(self.evidence_source, self.evidence_dialogue_turn_order)
        return self


class ConfirmedWorldFactDelta(BaseModel):
    """Objective world truth -- a strictly higher authority bar than
    Character knowledge. See _WorldFactEvidenceSource."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["WORLD_FACT_DELTA"] = "WORLD_FACT_DELTA"
    operation: Literal["CREATE", "UPDATE", "RETRACT"]
    target_stable_id: str | None = None
    fact_summary: str = Field(min_length=1, max_length=200)
    related_entity_keys: tuple[str, ...] | None = Field(default=None, min_length=1, max_length=16)
    evidence_source: _WorldFactEvidenceSource
    evidence_detail: str = Field(min_length=1, max_length=300)

    @field_validator("related_entity_keys")
    @classmethod
    def validate_related_entity_keys(
        cls, value: tuple[str, ...] | None
    ) -> tuple[str, ...] | None:
        return _normalize_related_entity_keys(value)

    @model_validator(mode="after")
    def validate_shape(self) -> ConfirmedWorldFactDelta:
        _validate_create_update_retract_shape(self.operation, self.target_stable_id)
        return self


class ConfirmedRelationshipDelta(BaseModel):
    """Option A (LF2-R4T-F14-B3 plan sec. 4/13): the reviewer confirms the
    RESULTING current relationship state directly -- no arithmetic over
    qualitative free text, no invented ordinal trust/tension model. Pair
    identity is always backend-derived (relationship_pair_key in
    story/memory_updates.py) from these two validated entity keys -- never
    caller-supplied, never frozenset-iteration-order-dependent."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["RELATIONSHIP_DELTA"] = "RELATIONSHIP_DELTA"
    entity_a: str = Field(min_length=1)
    entity_b: str = Field(min_length=1)
    resulting_closeness: str | None = Field(default=None, max_length=200)
    resulting_trust: str | None = Field(default=None, max_length=200)
    resulting_current_tension: str | None = Field(default=None, max_length=200)
    resulting_unspoken_issue: str | None = Field(default=None, max_length=200)
    resolved_unspoken_issue: bool = False
    resulting_current_bid: str | None = Field(default=None, max_length=200)
    evidence_source: _EvidenceSource
    evidence_detail: str = Field(min_length=1, max_length=300)
    evidence_dialogue_turn_order: int | None = None

    @field_validator("entity_a", "entity_b")
    @classmethod
    def validate_entities(cls, value: str) -> str:
        return _reject_local_subject_label(value)

    @model_validator(mode="after")
    def validate_shape(self) -> ConfirmedRelationshipDelta:
        if self.entity_a.casefold() == self.entity_b.casefold():
            raise ValueError("a relationship requires two distinct entities")
        if not any((
            self.resulting_closeness, self.resulting_trust, self.resulting_current_tension,
            self.resulting_unspoken_issue, self.resolved_unspoken_issue, self.resulting_current_bid,
        )):
            raise ValueError("a relationship delta must confirm at least one resulting field")
        _validate_evidence_shape(self.evidence_source, self.evidence_dialogue_turn_order)
        return self


class ConfirmedPromiseDelta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["PROMISE_DELTA"] = "PROMISE_DELTA"
    operation: Literal["CREATE", "UPDATE"]
    target_stable_id: str | None = None
    speaker: str | None = None
    target: str | None = None
    content: str | None = Field(default=None, max_length=200)
    resolution_status: Literal["FULFILLED", "BROKEN", "WITHDRAWN"] | None = None
    evidence_source: _EvidenceSource
    evidence_detail: str = Field(min_length=1, max_length=300)
    evidence_dialogue_turn_order: int | None = None

    @field_validator("speaker", "target")
    @classmethod
    def validate_participants(cls, value: str | None) -> str | None:
        return _reject_local_subject_label(value) if value is not None else None

    @model_validator(mode="after")
    def validate_shape(self) -> ConfirmedPromiseDelta:
        _validate_create_update_retract_shape(self.operation, self.target_stable_id, allow_retract=False)
        if self.operation == "CREATE" and not (self.speaker and self.target and self.content):
            raise ValueError("CREATE requires speaker, target, and content")
        if self.operation == "UPDATE" and self.resolution_status is None:
            raise ValueError("UPDATE requires resolution_status")
        _validate_evidence_shape(self.evidence_source, self.evidence_dialogue_turn_order)
        return self


class ConfirmedCallbackDelta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["CALLBACK_DELTA"] = "CALLBACK_DELTA"
    operation: Literal["CREATE", "UPDATE"]
    target_stable_id: str | None = None
    setup_summary: str | None = Field(default=None, max_length=200)
    payoff_summary: str | None = Field(default=None, max_length=200)
    related_entity_keys: tuple[str, ...] | None = Field(default=None, min_length=1, max_length=16)
    evidence_source: _EvidenceSource
    evidence_detail: str = Field(min_length=1, max_length=300)
    evidence_dialogue_turn_order: int | None = None

    @field_validator("related_entity_keys")
    @classmethod
    def validate_related_entity_keys(
        cls, value: tuple[str, ...] | None
    ) -> tuple[str, ...] | None:
        return _normalize_related_entity_keys(value)

    @model_validator(mode="after")
    def validate_shape(self) -> ConfirmedCallbackDelta:
        _validate_create_update_retract_shape(self.operation, self.target_stable_id, allow_retract=False)
        if self.operation == "CREATE" and not self.setup_summary:
            raise ValueError("CREATE requires setup_summary")
        if self.operation == "UPDATE" and not self.payoff_summary:
            raise ValueError("UPDATE requires payoff_summary")
        _validate_evidence_shape(self.evidence_source, self.evidence_dialogue_turn_order)
        return self


class ConfirmedThreadDelta(BaseModel):
    """Reuses UnresolvedThread's existing OPEN/DEVELOPING/RESOLVED
    vocabulary and thread_id-as-stable-identity role -- no parallel model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["THREAD_DELTA"] = "THREAD_DELTA"
    operation: Literal["CREATE", "UPDATE"]
    target_stable_id: str | None = None
    summary: str | None = Field(default=None, max_length=200)
    current_state: str | None = Field(default=None, max_length=200)
    status: Literal["OPEN", "DEVELOPING", "RESOLVED"] | None = None
    priority: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    related_entity_keys: tuple[str, ...] | None = Field(default=None, min_length=1, max_length=16)
    evidence_source: _EvidenceSource
    evidence_detail: str = Field(min_length=1, max_length=300)
    evidence_dialogue_turn_order: int | None = None

    @field_validator("related_entity_keys")
    @classmethod
    def validate_related_entity_keys(
        cls, value: tuple[str, ...] | None
    ) -> tuple[str, ...] | None:
        return _normalize_related_entity_keys(value)

    @model_validator(mode="after")
    def validate_shape(self) -> ConfirmedThreadDelta:
        _validate_create_update_retract_shape(self.operation, self.target_stable_id, allow_retract=False)
        if self.operation == "CREATE" and not self.summary:
            raise ValueError("CREATE requires summary")
        if self.operation == "UPDATE" and not (self.current_state and self.status):
            raise ValueError("UPDATE requires current_state and status")
        _validate_evidence_shape(self.evidence_source, self.evidence_dialogue_turn_order)
        return self


ConfirmedMemoryDeltaInput = Annotated[
    ConfirmedKnowledgeDelta | ConfirmedWorldFactDelta | ConfirmedRelationshipDelta | ConfirmedPromiseDelta | ConfirmedCallbackDelta | ConfirmedThreadDelta,
    Field(discriminator="kind"),
]


class CanonicalMemoryDeltaEventPayloadV1(BaseModel):
    """The durable v1 StoryEvent payload for StoryEventType.MEMORY_DELTA_
    CONFIRMED. Backend-owned provenance (episode_id/candidate_id/clip_id/
    clip_index/stable_id) is stamped by story/memory_updates.py::
    stamp_canonical_memory_delta -- never supplied directly by a reviewer/
    API caller (LF2-R4T-F14-B3 authorization sec. 3). ``delta`` is the
    already-validated reviewer-confirmed semantic content (ConfirmedMemory
    DeltaInput); ``stable_id`` is the backend-resolved canonical identity
    (generated for CREATE, verified-existing for UPDATE/RETRACT, or the
    backend-derived sorted-pair key for RELATIONSHIP_DELTA)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory_event_schema_version: Literal[1] = 1
    episode_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    clip_id: str = Field(min_length=1)
    clip_index: int = Field(ge=1)
    stable_id: str = Field(min_length=1)
    delta: ConfirmedMemoryDeltaInput


class StoryProjectionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    episode_id: str
    last_event_sequence: int = Field(default=0, ge=0)
    bible: EpisodeBible | None = None
    memory: StoryMemory = StoryMemory()
    clock: StoryClockSnapshot = StoryClockSnapshot()
    pacing: PacingReport | None = None


class StoryChangeObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dimensions: tuple[StoryChangeDimension, ...] = ()
    summary: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def unique_dimensions(self) -> StoryChangeObservation:
        if len(self.dimensions) != len(set(self.dimensions)):
            raise ValueError("change dimensions must be unique")
        return self
