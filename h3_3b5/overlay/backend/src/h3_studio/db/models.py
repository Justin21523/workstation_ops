# backend/src/h3_studio/db/models.py
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from h3_studio.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from h3_studio.domain.enums import (
    CandidateStatus,
    ClipStatus,
    PlanningRevisionStatus,
    PlanningRevisionType,
    ProductionStatus,
    ReferenceMediaType,
    ReferenceSlotKind,
    RenderJobStatus,
    RetryAction,
    StoryActorType,
    StoryEventType,
    StoryUnitStatus,
    WorkflowMode,
)
from h3_studio.domain.workflow import validate_workflow_capabilities


def enum_column(enum_type: type[Any], name: str) -> SAEnum:
    return SAEnum(
        enum_type,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
    )


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    episodes: Mapped[list[Episode]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    references: Mapped[list[Reference]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    entities: Mapped[list[Entity]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    subjects: Mapped[list[Subject]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    speakers: Mapped[list[Speaker]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    reference_presets: Mapped[list[ReferencePreset]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    workflow_profiles: Mapped[list[WorkflowProfile]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ApplicationSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Application-owned preferences, independent from project production data."""

    __tablename__ = "application_settings"

    scope_key: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class Episode(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "episodes"
    __table_args__ = (
        UniqueConstraint("project_id", "episode_number", name="episode_number_per_project"),
        CheckConstraint("episode_number >= 1", name="episode_number_positive"),
        CheckConstraint("target_runtime_sec > 0", name="target_runtime_positive"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    target_runtime_sec: Mapped[int] = mapped_column(Integer, default=600, nullable=False)
    bible_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by: Mapped[str | None] = mapped_column(String(160))
    canonical_story_state_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    production_status: Mapped[ProductionStatus] = mapped_column(
        enum_column(ProductionStatus, "production_status"),
        default=ProductionStatus.IDLE,
        nullable=False,
    )
    current_clip_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "clips.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_episodes_current_clip_id_clips",
        ),
        nullable=True,
    )
    last_canonical_clip_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "clips.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_episodes_last_canonical_clip_id_clips",
        ),
        nullable=True,
    )
    # LF2-R4T-F13: single-flight production-work ownership. At most one
    # non-terminal unit of production work may be active for this Episode at
    # a time -- claimed via a conditional UPDATE (WHERE
    # active_production_command_id IS NULL) so a second concurrent caller
    # (manual retry racing an automatic Phase B regeneration, or a Discord
    # retry) never starts a second LLM/render request; it observes the
    # existing command instead. This backend tracks in-flight work via two
    # separate tables (ProductionCommand for review-triggered Phase B,
    # PipelineRun for auto-prepare-next) -- no FK constraint here since the
    # token may reference either; active_production_command_kind says which.
    # See production/production_lease.py.
    active_production_command_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    active_production_command_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)

    project: Mapped[Project] = relationship(back_populates="episodes")
    acts: Mapped[list[Act]] = relationship(
        back_populates="episode", cascade="all, delete-orphan", order_by="Act.sequence_number"
    )
    clips: Mapped[list[Clip]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        foreign_keys="Clip.episode_id",
        order_by="Clip.clip_index",
    )
    planning_revisions: Mapped[list[PlanningRevision]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        order_by="PlanningRevision.revision_number",
    )
    structure_revisions: Mapped[list[StoryStructureRevision]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        order_by="StoryStructureRevision.revision_number",
    )
    story_ledger: Mapped[list[StoryLedgerEntry]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        order_by="StoryLedgerEntry.clip_index",
    )
    story_events: Mapped[list[StoryEvent]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        order_by="StoryEvent.sequence_number",
    )
    story_projection: Mapped[StoryProjection | None] = relationship(
        back_populates="episode", cascade="all, delete-orphan", uselist=False
    )
    memory_revisions: Mapped[list[StoryMemoryRevision]] = relationship(
        back_populates="episode",
        cascade="all, delete-orphan",
        order_by="StoryMemoryRevision.revision_number",
    )
    pipeline_runs: Mapped[list[PipelineRun]] = relationship(
        back_populates="episode", cascade="all, delete-orphan", order_by="PipelineRun.created_at"
    )
    current_clip: Mapped[Clip | None] = relationship(
        foreign_keys=[current_clip_id], post_update=True
    )
    last_canonical_clip: Mapped[Clip | None] = relationship(
        foreign_keys=[last_canonical_clip_id], post_update=True
    )


class StoryEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "story_events"
    __table_args__ = (
        UniqueConstraint("episode_id", "sequence_number", name="story_event_sequence_per_episode"),
        UniqueConstraint(
            "episode_id",
            "idempotency_key",
            name="story_event_idempotency_per_episode",
        ),
        CheckConstraint("sequence_number >= 1", name="story_event_sequence_positive"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[StoryEventType] = mapped_column(
        enum_column(StoryEventType, "story_event_type"), nullable=False
    )
    aggregate_type: Mapped[str] = mapped_column(String(120), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_type: Mapped[StoryActorType] = mapped_column(
        enum_column(StoryActorType, "story_actor_type"), nullable=False
    )
    actor_id: Mapped[str | None] = mapped_column(String(160))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(160))
    idempotency_key: Mapped[str | None] = mapped_column(String(240))
    schema_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    previous_hash: Mapped[str | None] = mapped_column(String(128))
    event_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    episode: Mapped[Episode] = relationship(back_populates="story_events")


class StoryProjection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "story_projections"
    __table_args__ = (UniqueConstraint("episode_id", name="story_projection_episode_unique"),)

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    last_event_sequence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bible_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    memory_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    clock_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    pacing_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    projection_hash: Mapped[str | None] = mapped_column(String(128))

    episode: Mapped[Episode] = relationship(back_populates="story_projection")


class StoryMemoryRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "story_memory_revisions"
    __table_args__ = (
        UniqueConstraint(
            "episode_id",
            "revision_number",
            name="memory_revision_number_per_episode",
        ),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[PlanningRevisionStatus] = mapped_column(
        enum_column(PlanningRevisionStatus, "story_memory_revision_status"),
        default=PlanningRevisionStatus.PROPOSED,
        nullable=False,
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    source_model: Mapped[str | None] = mapped_column(String(200))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[datetime | None]

    episode: Mapped[Episode] = relationship(back_populates="memory_revisions")


class PlanningRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "planning_revisions"
    __table_args__ = (
        UniqueConstraint("episode_id", "revision_number", name="revision_number_per_episode"),
        CheckConstraint("revision_number >= 1", name="revision_number_positive"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_type: Mapped[PlanningRevisionType] = mapped_column(
        enum_column(PlanningRevisionType, "planning_revision_type"), nullable=False
    )
    status: Mapped[PlanningRevisionStatus] = mapped_column(
        enum_column(PlanningRevisionStatus, "planning_revision_status"),
        default=PlanningRevisionStatus.PROPOSED,
        nullable=False,
    )
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    base_story_fingerprint: Mapped[str | None] = mapped_column(String(128))
    source_model: Mapped[str | None] = mapped_column(String(200))
    prompt_version: Mapped[str | None] = mapped_column(String(120))
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[datetime | None]

    episode: Mapped[Episode] = relationship(back_populates="planning_revisions")


class StoryStructureRevision(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "story_structure_revisions"
    __table_args__ = (
        UniqueConstraint(
            "episode_id", "revision_number", name="structure_revision_number_per_episode"
        ),
        UniqueConstraint(
            "episode_id", "idempotency_key", name="structure_revision_idempotency_per_episode"
        ),
        CheckConstraint("revision_number >= 1", name="structure_revision_positive"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    actor: Mapped[str] = mapped_column(String(160), nullable=False)
    source: Mapped[str] = mapped_column(String(60), nullable=False)
    change_type: Mapped[str] = mapped_column(String(80), nullable=False)
    affected_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    before_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    after_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(240), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    episode: Mapped[Episode] = relationship(back_populates="structure_revisions")


class StoryLedgerEntry(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "story_ledger_entries"
    __table_args__ = (
        UniqueConstraint("episode_id", "clip_id", name="ledger_clip_per_episode"),
        UniqueConstraint("episode_id", "clip_index", name="ledger_index_per_episode"),
        CheckConstraint("clip_index >= 1", name="ledger_clip_index_positive"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    clip_index: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_ending_state_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    first_speaker: Mapped[str | None] = mapped_column(String(160))
    last_speaker: Mapped[str | None] = mapped_column(String(160))
    context_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    episode: Mapped[Episode] = relationship(back_populates="story_ledger")
    clip: Mapped[Clip] = relationship()
    candidate: Mapped[Candidate] = relationship()


class Act(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "acts"
    __table_args__ = (
        UniqueConstraint("episode_id", "sequence_number", name="act_sequence_per_episode"),
        CheckConstraint("sequence_number >= 1", name="act_sequence_positive"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str | None] = mapped_column(Text)
    target_runtime_sec: Mapped[int | None] = mapped_column(Integer)
    entry_state_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    exit_state_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    dramatic_function: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[StoryUnitStatus] = mapped_column(
        enum_column(StoryUnitStatus, "story_unit_status"),
        default=StoryUnitStatus.PLANNED,
        nullable=False,
    )
    archived_at: Mapped[datetime | None] = mapped_column(nullable=True)
    archived_by: Mapped[str | None] = mapped_column(String(160))

    episode: Mapped[Episode] = relationship(back_populates="acts")
    scenes: Mapped[list[Scene]] = relationship(
        back_populates="act", cascade="all, delete-orphan", order_by="Scene.sequence_number"
    )


class Scene(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "scenes"
    __table_args__ = (
        UniqueConstraint("act_id", "sequence_number", name="scene_sequence_per_act"),
        CheckConstraint("sequence_number >= 1", name="scene_sequence_positive"),
    )

    act_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("acts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    location: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[str | None] = mapped_column(Text)
    goal: Mapped[str | None] = mapped_column(Text)
    conflict: Mapped[str | None] = mapped_column(Text)
    entry_state_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    required_exit_state_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    camera_profile: Mapped[str | None] = mapped_column(Text)
    dialogue_density: Mapped[str | None] = mapped_column(Text)
    target_runtime_sec: Mapped[int | None] = mapped_column(Integer)
    estimated_clip_budget: Mapped[int | None] = mapped_column(Integer)
    participants_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    entry_transition: Mapped[str | None] = mapped_column(Text)
    exit_transition: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    transition_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[StoryUnitStatus] = mapped_column(
        enum_column(StoryUnitStatus, "story_unit_status"),
        default=StoryUnitStatus.PLANNED,
        nullable=False,
    )
    archived_at: Mapped[datetime | None] = mapped_column(nullable=True)
    archived_by: Mapped[str | None] = mapped_column(String(160))

    act: Mapped[Act] = relationship(back_populates="scenes")
    beats: Mapped[list[Beat]] = relationship(
        back_populates="scene", cascade="all, delete-orphan", order_by="Beat.sequence_number"
    )


class Beat(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "beats"
    __table_args__ = (
        UniqueConstraint("scene_id", "sequence_number", name="beat_sequence_per_scene"),
        CheckConstraint("sequence_number >= 1", name="beat_sequence_positive"),
        CheckConstraint("min_clip_budget >= 0", name="beat_min_budget_nonnegative"),
        CheckConstraint("min_clip_budget <= target_clip_budget", name="beat_min_lte_target_budget"),
        CheckConstraint("target_clip_budget <= max_clip_budget", name="beat_target_lte_max_budget"),
    )

    scene_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    entry_state_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    trigger: Mapped[str | None] = mapped_column(Text)
    required_events_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    emotional_change_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    exit_state_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    next_story_pressure: Mapped[str | None] = mapped_column(Text)
    min_clip_budget: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    target_clip_budget: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    max_clip_budget: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    exit_condition: Mapped[str | None] = mapped_column(Text)
    objective: Mapped[str | None] = mapped_column(Text)
    character_change: Mapped[str | None] = mapped_column(Text)
    dialogue_intent: Mapped[str | None] = mapped_column(Text)
    visual_intent: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    progress_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[StoryUnitStatus] = mapped_column(
        enum_column(StoryUnitStatus, "story_unit_status"),
        default=StoryUnitStatus.PLANNED,
        nullable=False,
    )
    archived_at: Mapped[datetime | None] = mapped_column(nullable=True)
    archived_by: Mapped[str | None] = mapped_column(String(160))

    scene: Mapped[Scene] = relationship(back_populates="beats")
    events: Mapped[list[BeatEvent]] = relationship(
        back_populates="beat", cascade="all, delete-orphan", order_by="BeatEvent.sequence_number"
    )


class BeatEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stable identity for an authored required Beat event.

    ``Beat.required_events_json`` remains the compatibility source for older
    projects. New imports persist the event ID/title separately so planner
    proposals can refer to an event without using fragile prose matching.
    """

    __tablename__ = "beat_events"
    __table_args__ = (
        UniqueConstraint("beat_id", "event_key", name="beat_event_key_unique"),
        UniqueConstraint("beat_id", "sequence_number", name="beat_event_sequence_unique"),
    )

    beat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("beats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    authored_source: Mapped[str] = mapped_column(String(80), default="STORY_AUTHORITY", nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    beat: Mapped[Beat] = relationship(back_populates="events")


class BeatExecutionScheduleRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable versioned schedule materialized before LLM planning."""

    __tablename__ = "beat_execution_schedules"
    __table_args__ = (
        UniqueConstraint("beat_id", "schedule_version", name="beat_schedule_version_unique"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    beat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("beats.id", ondelete="CASCADE"), nullable=False, index=True
    )
    schedule_version: Mapped[str] = mapped_column(String(128), nullable=False)
    geometry_version: Mapped[str | None] = mapped_column(String(128))
    allocation_version: Mapped[str | None] = mapped_column(String(128))
    schedule_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class EpisodeRuntimeAllocation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Versioned geometry-aware episode runtime allocation."""

    __tablename__ = "episode_runtime_allocations"
    __table_args__ = (
        UniqueConstraint("episode_id", "allocation_version", name="episode_runtime_allocation_version"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    allocation_version: Mapped[str] = mapped_column(String(128), nullable=False)
    geometry_version: Mapped[str] = mapped_column(String(128), nullable=False)
    target_runtime_sec: Mapped[float] = mapped_column(Float, nullable=False)
    accepted_effective_runtime_sec: Mapped[float] = mapped_column(Float, nullable=False)
    remaining_runtime_sec: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_total_clip_count: Mapped[int] = mapped_column(Integer, nullable=False)
    remaining_clip_count: Mapped[int] = mapped_column(Integer, nullable=False)
    predicted_final_runtime_sec: Mapped[float] = mapped_column(Float, nullable=False)
    delta_from_target_sec: Mapped[float] = mapped_column(Float, nullable=False)
    runtime_tolerance_sec: Mapped[float] = mapped_column(Float, nullable=False)
    allocation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class DialogueLine(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Authored dialogue authority, kept separate from LLM creative prose."""

    __tablename__ = "dialogue_lines"
    __table_args__ = (
        UniqueConstraint("episode_id", "line_key", name="dialogue_line_key_per_episode"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scene_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scenes.id", ondelete="SET NULL"), index=True
    )
    beat_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("beats.id", ondelete="SET NULL"), index=True
    )
    line_key: Mapped[str] = mapped_column(String(160), nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_key: Mapped[str] = mapped_column(String(160), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(80), default="English", nullable=False)
    delivery_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    source: Mapped[str] = mapped_column(String(80), default="AUTHORED", nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Clip(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "clips"
    __table_args__ = (
        UniqueConstraint("episode_id", "clip_index", name="clip_index_per_episode"),
        CheckConstraint("clip_index >= 1", name="clip_index_positive"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    act_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("acts.id", ondelete="SET NULL"), index=True
    )
    scene_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scenes.id", ondelete="SET NULL"), index=True
    )
    beat_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("beats.id", ondelete="SET NULL"), index=True
    )
    clip_index: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ClipStatus] = mapped_column(
        enum_column(ClipStatus, "clip_status"), default=ClipStatus.PLANNED, nullable=False
    )
    previous_canonical_clip_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("clips.id", ondelete="SET NULL"), index=True
    )
    canonical_candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "candidates.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_clips_canonical_candidate_id_candidates",
        ),
        index=True,
    )
    purpose: Mapped[str | None] = mapped_column(Text)
    expected_ending_state_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    planning_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    planning_fingerprint: Mapped[str | None] = mapped_column(String(128), index=True)
    actual_ending_state_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    expected_first_speaker: Mapped[str | None] = mapped_column(String(160))
    expected_last_speaker: Mapped[str | None] = mapped_column(String(160))
    actual_first_speaker: Mapped[str | None] = mapped_column(String(160))
    actual_last_speaker: Mapped[str | None] = mapped_column(String(160))
    accepted_at: Mapped[datetime | None]

    episode: Mapped[Episode] = relationship(back_populates="clips", foreign_keys=[episode_id])
    act: Mapped[Act | None] = relationship()
    scene: Mapped[Scene | None] = relationship()
    beat: Mapped[Beat | None] = relationship()
    previous_canonical_clip: Mapped[Clip | None] = relationship(
        remote_side="Clip.id", foreign_keys=[previous_canonical_clip_id]
    )
    candidates: Mapped[list[Candidate]] = relationship(
        back_populates="clip",
        cascade="all, delete-orphan",
        foreign_keys="Candidate.clip_id",
        order_by="Candidate.candidate_number",
    )
    canonical_candidate: Mapped[Candidate | None] = relationship(
        foreign_keys=[canonical_candidate_id], post_update=True
    )


class WorkflowProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workflow_profiles"
    __table_args__ = (
        UniqueConstraint("project_id", "key", "version", name="workflow_key_version"),
        CheckConstraint("version >= 1", name="workflow_version_positive"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    backend_key: Mapped[str] = mapped_column(String(160), nullable=False)
    mode: Mapped[WorkflowMode] = mapped_column(
        enum_column(WorkflowMode, "workflow_mode"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    template_path: Mapped[str | None] = mapped_column(Text)
    manifest_path: Mapped[str | None] = mapped_column(Text)
    template_checksum: Mapped[str | None] = mapped_column(String(128))
    capabilities_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    required_models_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    runtime_config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    project: Mapped[Project] = relationship(back_populates="workflow_profiles")
    reference_bindings: Mapped[list[ReferenceBinding]] = relationship(
        back_populates="workflow_profile"
    )

    @validates("capabilities_json")
    def validate_capabilities(self, _key: str, value: dict[str, Any]) -> dict[str, Any]:
        return validate_workflow_capabilities(value).model_dump(mode="json")


class Candidate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "candidates"
    __table_args__ = (
        UniqueConstraint("clip_id", "candidate_number", name="candidate_number_per_clip"),
        CheckConstraint("candidate_number >= 1", name="candidate_number_positive"),
        CheckConstraint("seed IS NULL OR seed >= 0", name="candidate_seed_nonnegative"),
        CheckConstraint(
            "video_context IS NULL OR video_context >= 0",
            name="candidate_video_context_nonnegative",
        ),
        CheckConstraint(
            "audio_context IS NULL OR audio_context >= 0",
            name="candidate_audio_context_nonnegative",
        ),
    )

    clip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[CandidateStatus] = mapped_column(
        enum_column(CandidateStatus, "candidate_status"),
        default=CandidateStatus.PLANNED,
        nullable=False,
    )
    parent_candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidates.id", ondelete="SET NULL"), index=True
    )
    retry_action: Mapped[RetryAction | None] = mapped_column(
        enum_column(RetryAction, "retry_action")
    )
    clip_spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    final_prompt: Mapped[str | None] = mapped_column(Text)
    seed: Mapped[int | None] = mapped_column(BigInteger)
    workflow_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workflow_profiles.id", ondelete="RESTRICT"), index=True
    )
    workflow_profile_version: Mapped[int | None] = mapped_column(Integer)
    workflow_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    # Immutable F5 evidence of the complete pre-render production contract.
    # Nullable keeps historical R4 candidates readable without rewriting them.
    production_contract_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    production_contract_hash: Mapped[str | None] = mapped_column(String(128), index=True)
    # M1 immutable execution evidence. Nullable preserves historical
    # Candidates without rewriting their snapshots.
    execution_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    video_context: Mapped[int | None] = mapped_column(Integer)
    audio_context: Mapped[int | None] = mapped_column(Integer)
    prompt_master_version: Mapped[str | None] = mapped_column(String(120))
    manual_override_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    video_path: Mapped[str | None] = mapped_column(Text)
    latent_path: Mapped[str | None] = mapped_column(Text)
    canonical_video_path: Mapped[str | None] = mapped_column(Text)
    canonical_latent_path: Mapped[str | None] = mapped_column(Text)
    output_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # F8 Section 2: additive CandidateArtifactSet provenance snapshot.
    # Nullable/additive so historical Candidates remain readable without
    # rewriting them; built on read via
    # CandidateArtifactSet.from_candidate_output_metadata when absent.
    artifact_set_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # F8 Section 6: last CanonicalLatentSafetyDecision.reason/status, kept as
    # a flat column for fast filtering without parsing qc_review_json.
    canonical_safety_status: Mapped[str | None] = mapped_column(String(64))
    # F8 Section 3/5: AudioOutputPolicy governing this Candidate's delivery.
    # Historical rows default to H3_NATIVE_SPEECH (the only mode that existed
    # before F8).
    audio_output_policy: Mapped[str] = mapped_column(
        String(64), default="H3_NATIVE_SPEECH", server_default="H3_NATIVE_SPEECH", nullable=False
    )
    # Nullable for legacy/manual Candidates. Automatic production commands
    # populate this immutable idempotency key so a retry cannot create a
    # second Candidate after a process interruption.
    production_command_key: Mapped[str | None] = mapped_column(String(240), index=True)
    qc_review_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    telemetry_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    review_notes: Mapped[str | None] = mapped_column(Text)
    rendered_at: Mapped[datetime | None]
    approved_at: Mapped[datetime | None]
    rejected_at: Mapped[datetime | None]
    superseded_at: Mapped[datetime | None]
    superseded_reason: Mapped[str | None] = mapped_column(Text)

    clip: Mapped[Clip] = relationship(back_populates="candidates", foreign_keys=[clip_id])
    parent_candidate: Mapped[Candidate | None] = relationship(
        remote_side="Candidate.id", foreign_keys=[parent_candidate_id]
    )
    workflow_profile: Mapped[WorkflowProfile | None] = relationship()
    render_jobs: Mapped[list[RenderJob]] = relationship(
        back_populates="candidate",
        cascade="all, delete-orphan",
        order_by="RenderJob.attempt_number",
    )


class Reference(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "references"
    __table_args__ = (
        UniqueConstraint("project_id", "key", "version", name="reference_key_version"),
        CheckConstraint("version >= 1", name="reference_version_positive"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    media_type: Mapped[ReferenceMediaType] = mapped_column(
        enum_column(ReferenceMediaType, "reference_media_type"), nullable=False
    )
    source_uri: Mapped[str] = mapped_column(Text, nullable=False)
    managed_path: Mapped[str | None] = mapped_column(Text)
    paired_audio_uri: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    supersedes_reference_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("references.id", ondelete="SET NULL"), index=True
    )
    checksum: Mapped[str | None] = mapped_column(String(128))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tags_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    project: Mapped[Project] = relationship(back_populates="references")
    supersedes: Mapped[Reference | None] = relationship(
        remote_side="Reference.id", foreign_keys=[supersedes_reference_id]
    )
    bindings: Mapped[list[ReferenceBinding]] = relationship(
        back_populates="reference", cascade="all, delete-orphan"
    )
    preset_members: Mapped[list[ReferencePresetMember]] = relationship(
        back_populates="reference", cascade="all, delete-orphan"
    )


class Entity(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reference_entities"
    __table_args__ = (UniqueConstraint("project_id", "key", name="entity_key_per_project"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(80), default="CHARACTER", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    project: Mapped[Project] = relationship(back_populates="entities")
    subjects: Mapped[list[Subject]] = relationship(back_populates="entity")
    speakers: Mapped[list[Speaker]] = relationship(back_populates="entity")


class Subject(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reference_subjects"
    __table_args__ = (UniqueConstraint("project_id", "key", name="subject_key_per_project"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reference_entities.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    project: Mapped[Project] = relationship(back_populates="subjects")
    entity: Mapped[Entity] = relationship(back_populates="subjects")
    speakers: Mapped[list[Speaker]] = relationship(back_populates="subject")
    preset_members: Mapped[list[ReferencePresetMember]] = relationship(back_populates="subject")


class Speaker(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reference_speakers"
    __table_args__ = (UniqueConstraint("project_id", "key", name="speaker_key_per_project"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reference_subjects.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reference_entities.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    project: Mapped[Project] = relationship(back_populates="speakers")
    subject: Mapped[Subject] = relationship(back_populates="speakers")
    entity: Mapped[Entity] = relationship(back_populates="speakers")
    preset_members: Mapped[list[ReferencePresetMember]] = relationship(back_populates="speaker")


class ReferencePreset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reference_presets"
    __table_args__ = (
        UniqueConstraint("project_id", "key", "version", name="preset_key_version_per_project"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source: Mapped[str] = mapped_column(String(80), default="PROJECT", nullable=False)
    members: Mapped[list[ReferencePresetMember]] = relationship(
        back_populates="preset", cascade="all, delete-orphan"
    )
    project: Mapped[Project] = relationship(back_populates="reference_presets")


class ReferencePresetMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reference_preset_members"
    __table_args__ = (
        UniqueConstraint("preset_id", "slot_kind", "slot_index", name="preset_slot_unique"),
        CheckConstraint("slot_index >= 1", name="preset_slot_index_positive"),
    )

    preset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reference_presets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reference_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("references.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    subject_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reference_subjects.id", ondelete="RESTRICT"), index=True
    )
    speaker_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("reference_speakers.id", ondelete="RESTRICT"), index=True
    )
    slot_kind: Mapped[ReferenceSlotKind] = mapped_column(
        enum_column(ReferenceSlotKind, "preset_slot_kind"), nullable=False
    )
    slot_index: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(80), default="CUSTOM", nullable=False)
    is_primary_voice: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    preset: Mapped[ReferencePreset] = relationship(back_populates="members")
    reference: Mapped[Reference] = relationship(back_populates="preset_members")
    subject: Mapped[Subject | None] = relationship(back_populates="preset_members")
    speaker: Mapped[Speaker | None] = relationship(back_populates="preset_members")


class ReferenceBinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "reference_bindings"
    __table_args__ = (
        UniqueConstraint(
            "reference_id",
            "workflow_profile_id",
            "slot_kind",
            "slot_index",
            name="reference_workflow_slot",
        ),
        CheckConstraint("slot_index IS NULL OR slot_index >= 1", name="slot_index_positive"),
    )

    reference_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("references.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workflow_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workflow_profiles.id", ondelete="SET NULL"), index=True
    )
    subject_key: Mapped[str | None] = mapped_column(String(160))
    speaker_key: Mapped[str | None] = mapped_column(String(160))
    entity_label: Mapped[str | None] = mapped_column(String(240))
    slot_kind: Mapped[ReferenceSlotKind | None] = mapped_column(
        enum_column(ReferenceSlotKind, "reference_slot_kind")
    )
    slot_index: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tags_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)

    reference: Mapped[Reference] = relationship(back_populates="bindings")
    workflow_profile: Mapped[WorkflowProfile | None] = relationship(
        back_populates="reference_bindings"
    )


class RenderJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "render_jobs"
    __table_args__ = (
        UniqueConstraint("candidate_id", "attempt_number", name="render_attempt_per_candidate"),
        CheckConstraint("attempt_number >= 1", name="render_attempt_positive"),
        CheckConstraint("progress >= 0 AND progress <= 1", name="render_progress_range"),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[RenderJobStatus] = mapped_column(
        enum_column(RenderJobStatus, "render_job_status"),
        default=RenderJobStatus.CREATED,
        nullable=False,
    )
    backend_key: Mapped[str] = mapped_column(String(160), nullable=False)
    external_job_id: Mapped[str | None] = mapped_column(String(240), index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    queued_at: Mapped[datetime | None]
    render_authorized_at: Mapped[datetime | None]
    submitted_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    error_code: Mapped[str | None] = mapped_column(String(160))
    error_message: Mapped[str | None] = mapped_column(Text)
    output_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    retry_after: Mapped[datetime | None]
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    paused_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    quarantined_at: Mapped[datetime | None]
    quarantine_reason: Mapped[str | None] = mapped_column(Text)

    candidate: Mapped[Candidate] = relationship(back_populates="render_jobs")


class NotificationEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable multi-channel notification and action envelope."""

    __tablename__ = "notification_events"
    __table_args__ = (UniqueConstraint("event_key", name="notification_event_key_unique"),)

    event_key: Mapped[str] = mapped_column(String(240), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    episode_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    clip_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    state_revision: Mapped[int | None] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), default="INFO", nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    target_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    channels_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    delivery_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    acknowledged_at: Mapped[datetime | None]
    deliveries: Mapped[list[NotificationDelivery]] = relationship(
        back_populates="notification", cascade="all, delete-orphan"
    )


class CandidateReviewEvidence(UUIDPrimaryKeyMixin, Base):
    """Append-only human evidence record for a Candidate review."""

    __tablename__ = "candidate_review_evidence"
    __table_args__ = (
        UniqueConstraint("candidate_id", "revision", name="candidate_review_evidence_revision"),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    evidence_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(240), nullable=False, unique=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProductionCommand(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable idempotency receipt for review/production commands."""

    __tablename__ = "production_commands"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="production_command_idempotency_unique"),
    )

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidates.id", ondelete="SET NULL"), index=True
    )
    command_type: Mapped[str] = mapped_column(String(60), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(240), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_hash: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="STARTED")
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(160))
    error_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None]
    target_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    parent_command_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    pipeline_run_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    current_stage: Mapped[str | None] = mapped_column(String(80))
    retryable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    claimed_at: Mapped[datetime | None]
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_successful_stage: Mapped[str | None] = mapped_column(String(80))
    # M3 watchdog evidence.  These are separate from ``last_transition_at``:
    # a long-running external stage may heartbeat without changing stage.
    stage_started_at: Mapped[datetime | None]
    heartbeat_at: Mapped[datetime | None]
    checkpoint_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    failure_evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    retry_strategy: Mapped[str | None] = mapped_column(String(40))
    last_transition_at: Mapped[datetime | None]
    scope_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class DialogueContinuationPlanRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable ordered dialogue chain; segments are materialized sequentially."""

    __tablename__ = "dialogue_continuation_plans"
    __table_args__ = (UniqueConstraint("continuation_id", name="dialogue_continuation_id_unique"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    beat_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("beats.id", ondelete="CASCADE"), nullable=False, index=True)
    dramatic_unit_id: Mapped[str] = mapped_column(String(240), nullable=False)
    continuation_id: Mapped[str] = mapped_column(String(160), nullable=False)
    source_dialogue_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False)
    current_segment_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    allocation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    completed_at: Mapped[datetime | None]


class DialogueContinuationSegmentRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One exact dialogue segment and its approved canonical chain link."""

    __tablename__ = "dialogue_continuation_segments"
    __table_args__ = (UniqueConstraint("plan_id", "segment_index", name="dialogue_segment_ordinal_unique"),)

    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dialogue_continuation_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    continuation_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    beat_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("beats.id", ondelete="CASCADE"), nullable=False, index=True)
    clip_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clips.id", ondelete="SET NULL"), index=True)
    approved_candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("candidates.id", ondelete="SET NULL"), index=True)
    previous_canonical_candidate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("candidates.id", ondelete="SET NULL"), index=True)
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_sequence_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    dialogue_text: Mapped[str] = mapped_column(Text, nullable=False)
    dialogue_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    planned_silent_head_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    planned_silent_tail_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PLANNED")
    completed_at: Mapped[datetime | None]


class CandidateQualityReportRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Versioned aggregate of deterministic and model-backed QC evidence."""

    __tablename__ = "candidate_quality_reports"
    __table_args__ = (UniqueConstraint("candidate_id", "revision", name="candidate_quality_revision_unique"),)

    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    overall_status: Mapped[str] = mapped_column(String(24), nullable=False)
    components_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    report_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ProductionQualityRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Episode-scoped ledger for cautious automated QC/autopilot runs."""

    __tablename__ = "production_quality_runs"
    __table_args__ = (
        UniqueConstraint("run_key", name="production_quality_run_key_unique"),
    )

    run_key: Mapped[str] = mapped_column(String(240), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    mode: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_profile: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RUNNING")
    stop_reason: Mapped[str | None] = mapped_column(String(160))
    max_decisions: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    max_consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductionQualityDecision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Append-only automatic quality decision evidence."""

    __tablename__ = "production_quality_decisions"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="production_quality_decision_sequence_unique"),
        UniqueConstraint("candidate_id", "decision_key", name="production_quality_candidate_decision_unique"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("production_quality_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    decision_key: Mapped[str] = mapped_column(String(240), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    candidate_status_before: Mapped[str] = mapped_column(String(40), nullable=False)
    decision: Mapped[str] = mapped_column(String(40), nullable=False)
    policy_profile: Mapped[str] = mapped_column(String(40), nullable=False)
    overall_status: Mapped[str] = mapped_column(String(24), nullable=False)
    reason_codes_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    retry_action: Mapped[str | None] = mapped_column(String(40))
    review_command_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("production_commands.id", ondelete="SET NULL"), index=True
    )
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class ProductionCommandStageEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only durable timing/error evidence for a command stage."""

    __tablename__ = "production_command_stage_events"
    __table_args__ = (UniqueConstraint("command_id", "sequence", name="production_stage_sequence_unique"),)

    command_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("production_commands.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    error_code: Mapped[str | None] = mapped_column(String(160))
    safe_diagnostic: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(String(240), nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class NotificationDelivery(UUIDPrimaryKeyMixin, Base):
    """One durable delivery receipt per notification channel."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "notification_id", "channel", name="notification_delivery_channel_unique"
        ),
    )

    notification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notification_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    external_message_id: Mapped[str | None] = mapped_column(String(240))
    external_channel_id: Mapped[str | None] = mapped_column(String(240))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]
    payload_hash: Mapped[str | None] = mapped_column(String(128))
    claimed_at: Mapped[datetime | None]
    next_attempt_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    notification: Mapped[NotificationEvent] = relationship(back_populates="deliveries")


class NotificationActionAudit(UUIDPrimaryKeyMixin, Base):
    """Immutable audit record for an external or desktop review action."""

    __tablename__ = "notification_action_audits"

    notification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notification_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(160))
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class OperatorAudit(UUIDPrimaryKeyMixin, Base):
    """Audit record for runtime and recovery operations without a notification."""

    __tablename__ = "operator_audits"

    action: Mapped[str] = mapped_column(String(40), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(160))
    resource_type: Mapped[str] = mapped_column(String(40), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(160))
    outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class ModelArtifact(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable registry record for a locally discovered model artifact."""

    __tablename__ = "model_artifacts"
    __table_args__ = (
        UniqueConstraint("canonical_path", "revision", name="model_artifact_path_revision_unique"),
    )

    canonical_path: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    capabilities_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    revision: Mapped[str] = mapped_column(String(160), default="filesystem", nullable=False)
    checksum: Mapped[str | None] = mapped_column(String(128))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(32), default="DISCOVERED", nullable=False)
    verification_error: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    discovered_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    last_verified_at: Mapped[datetime | None]


class QCJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable full-QC request consumed by the isolated QC worker."""

    __tablename__ = "qc_jobs"
    __table_args__ = (UniqueConstraint("idempotency_key", name="qc_job_idempotency_unique"),)

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    input_checksum: Mapped[str | None] = mapped_column(String(128))
    requested_adapters_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    retry_after: Mapped[datetime | None]
    worker_id: Mapped[str | None] = mapped_column(String(160))
    error_message: Mapped[str | None] = mapped_column(Text)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(240), nullable=False)
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]

    candidate: Mapped[Candidate] = relationship()


class QCJobEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only event/evidence row for one adapter execution."""

    __tablename__ = "qc_job_events"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("qc_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    adapter_id: Mapped[str] = mapped_column(String(80), nullable=False)
    adapter_version: Mapped[str] = mapped_column(String(80), nullable=False)
    model_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_artifacts.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[float | None] = mapped_column(Float)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class QCWorkerHeartbeat(UUIDPrimaryKeyMixin, Base):
    """Last known liveness of an external QC worker process."""

    __tablename__ = "qc_worker_heartbeats"
    __table_args__ = (UniqueConstraint("worker_id", name="qc_worker_id_unique"),)

    worker_id: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    pid: Mapped[int | None] = mapped_column(Integer)
    device: Mapped[str | None] = mapped_column(String(80))
    detail_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class AssemblyRun(UUIDPrimaryKeyMixin, Base):
    """Immutable receipt for one episode validation or export attempt."""

    __tablename__ = "assembly_runs"
    __table_args__ = (UniqueConstraint("episode_id", "run_key", name="assembly_run_key_unique"),)

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_key: Mapped[str] = mapped_column(String(240), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    source_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    qc_report_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    output_path: Mapped[str | None] = mapped_column(Text)
    output_sha256: Mapped[str | None] = mapped_column(String(128))
    output_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    output_duration_sec: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None]

    episode: Mapped[Episode] = relationship()


class PipelineRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Durable orchestration state for one semi-automatic production run."""

    __tablename__ = "pipeline_runs"
    __table_args__ = (UniqueConstraint("idempotency_key", name="pipeline_run_idempotency_unique"),)

    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clip_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("clips.id", ondelete="SET NULL"), index=True
    )
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("candidates.id", ondelete="SET NULL"), index=True
    )
    stage: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    automation_mode: Mapped[str] = mapped_column(String(40), nullable=False)
    last_successful_stage: Mapped[str | None] = mapped_column(String(40))
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(160))
    error_message: Mapped[str | None] = mapped_column(Text)
    planning_evidence_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    actor_type: Mapped[str] = mapped_column(String(32), default="SYSTEM", nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(160))
    idempotency_key: Mapped[str] = mapped_column(String(240), nullable=False)
    started_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]

    episode: Mapped[Episode] = relationship(back_populates="pipeline_runs")


class PipelineRunEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only transition receipt for pipeline recovery and audit."""

    __tablename__ = "pipeline_run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="pipeline_event_sequence_unique"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(40))
    next_status: Mapped[str | None] = mapped_column(String(40))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), default="SYSTEM", nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(160))
    correlation_id: Mapped[str | None] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class WorkflowSet(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workflow_sets"

    key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    validation_state: Mapped[str] = mapped_column(String(80), default="UNVALIDATED", nullable=False)
    start_profile_key: Mapped[str] = mapped_column(String(160), nullable=False)
    continue_profile_key: Mapped[str] = mapped_column(String(160), nullable=False)
    speaker_fix_profile_key: Mapped[str] = mapped_column(String(160), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


__all__ = [
    "Act",
    "ApplicationSettings",
    "AssemblyRun",
    "Beat",
    "Candidate",
    "CandidateQualityReportRecord",
    "Clip",
    "DialogueContinuationPlanRecord",
    "DialogueContinuationSegmentRecord",
    "Episode",
    "ModelArtifact",
    "NotificationActionAudit",
    "NotificationDelivery",
    "NotificationEvent",
    "OperatorAudit",
    "PipelineRun",
    "PipelineRunEvent",
    "ProductionCommand",
    "ProductionCommandStageEvent",
    "ProductionQualityDecision",
    "ProductionQualityRun",
    "Project",
    "QCJob",
    "QCJobEvent",
    "QCWorkerHeartbeat",
    "Reference",
    "ReferenceBinding",
    "RenderJob",
    "Scene",
    "StoryStructureRevision",
    "WorkflowProfile",
    "WorkflowSet",
]


class PromptCharacter(TimestampMixin, Base):
    """Character registry for the r5-v3.1 prompt compiler (appearance text is draft until the Owner approves it)."""

    __tablename__ = "prompt_characters"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    speaker_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    character_id: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    possessive: Mapped[str] = mapped_column(String(12), nullable=False)
    appearance_text: Mapped[str] = mapped_column(Text, nullable=False)
    identity_marker: Mapped[str] = mapped_column(String(200), nullable=False)
    appearance_status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    picture_reference_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    original_audio_reference_id: Mapped[uuid.UUID | None] = mapped_column()
    derived_audio_reference_id: Mapped[uuid.UUID | None] = mapped_column()
    derived_audio_sha256: Mapped[str | None] = mapped_column(String(64))


class PromptScene(TimestampMixin, Base):
    """Scene registry: only authored descriptions; empty fields stay empty."""

    __tablename__ = "prompt_scenes"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    scene_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    location: Mapped[str] = mapped_column(Text, default="", nullable=False)
    time_of_day: Mapped[str] = mapped_column(Text, default="", nullable=False)
    lighting: Mapped[str] = mapped_column(Text, default="", nullable=False)
    landmarks: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ambience: Mapped[str] = mapped_column(Text, default="", nullable=False)
    people_policy: Mapped[str] = mapped_column(String(16), default="cast_only", nullable=False)
    default_blocking_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    reference_image_id: Mapped[uuid.UUID | None] = mapped_column()
    reference_image_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    empty_plate_reference_id: Mapped[uuid.UUID | None] = mapped_column()
    source_note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class EpisodePromptSetting(TimestampMixin, Base):
    """Per-Episode opt-in switch. No row = global default (off)."""

    __tablename__ = "episode_prompt_settings"

    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), primary_key=True)
    prompt_compiler: Mapped[str] = mapped_column(String(8), default="off", nullable=False)
    default_scene_id: Mapped[str | None] = mapped_column(String(80))
    options_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ClipPromptRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A recompiled prompt version of one Clip. Older Candidates and prompts are never overwritten."""

    __tablename__ = "clip_prompt_revisions"
    __table_args__ = (UniqueConstraint("clip_id", "revision", name="clip_prompt_revision_number"),)

    clip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    compiler_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_candidate_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    scene_id: Mapped[str | None] = mapped_column(String(80))
    overrides_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    compile_log_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class VoiceProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One versioned set of voice assets for a character, produced by voice-intake. Old versions are kept."""

    __tablename__ = "voice_profiles"
    __table_args__ = (UniqueConstraint("project_id", "character_id", "version", name="voice_profile_version"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    character_id: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    generation_reference_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    qc_centroid_path: Mapped[str] = mapped_column(Text, nullable=False)
    qc_centroid_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    grade: Mapped[str] = mapped_column(String(1), nullable=False)
    source_sha256_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class VoiceRosterSetting(TimestampMixin, Base):
    """Roster-level QC calibration, recomputed by voice-intake whenever a character changes."""

    __tablename__ = "voice_roster_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    margin_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    roster_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class CandidateSpeechWindow(TimestampMixin, Base):
    """Speech in/out measured by ASR on the rendered video; used only to trim assembly output."""

    __tablename__ = "candidate_speech_windows"

    candidate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True)
    speech_in: Mapped[float] = mapped_column(Float, nullable=False)
    speech_out: Mapped[float] = mapped_column(Float, nullable=False)
    words_json: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    voice_profiles_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    trim_cut_frames: Mapped[int | None] = mapped_column(Integer)
    trim_latent_path: Mapped[str | None] = mapped_column(Text)


class ClipTurnPlan(TimestampMixin, Base):
    """One speaking-turn segment produced by the backend expansion of a ClipSpec."""

    __tablename__ = "clip_turn_plans"

    clip_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clips.id", ondelete="CASCADE"), primary_key=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False, index=True)
    group_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    segment_count: Mapped[int] = mapped_column(Integer, nullable=False)
    workflow_role: Mapped[str] = mapped_column(String(16), nullable=False)
    speaker_key: Mapped[str | None] = mapped_column(String(40))
    spec_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    estimated_frames: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(40), nullable=False)
