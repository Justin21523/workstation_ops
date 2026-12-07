"""Typed, backend-owned story contracts shared by planning and production.

The database models remain the source of truth.  These immutable projections
make the boundary explicit: callers may display or serialize them, while an
LLM proposal cannot change any of the identifiers or pacing values.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StoryAuthoritySnapshot(BaseModel):
    """The authored hierarchy and immutable position for one Clip target."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    project_id: str = Field(min_length=1)
    episode_id: str = Field(min_length=1)
    act_id: str = Field(min_length=1)
    scene_id: str = Field(min_length=1)
    beat_id: str = Field(min_length=1)
    act_title: str = ""
    scene_title: str = ""
    beat_title: str = ""
    clip_index: int = Field(ge=1)
    beat_clip_number: int = Field(ge=1)
    min_clip_budget: int = Field(ge=0)
    target_clip_budget: int = Field(ge=0)
    max_clip_budget: int = Field(ge=0)
    exit_condition: str = ""
    accepted_clip_count: int = Field(ge=0)
    required_event_ids_satisfied: tuple[str, ...] = ()
    required_event_ids_remaining: tuple[str, ...] = ()
    required_event_titles_satisfied: tuple[str, ...] = ()
    required_event_titles_remaining: tuple[str, ...] = ()
    allowed_event_ids_this_clip: tuple[str, ...] = ()
    reserved_event_ids_for_future_clips: tuple[str, ...] = ()
    exit_eligible: bool = False
    exit_intent: str = ""
    schedule_status: str = ""
    schedule_version: str = ""
    current_scheduled_unit: dict[str, Any] = Field(default_factory=dict)
    remaining_scheduled_units: tuple[dict[str, Any], ...] = ()
    recently_completed_unit_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class ClipPlanningEnvelope(BaseModel):
    """The bounded dynamic suffix sent for one creative planning unit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = "r4t-f7-envelope-v1"
    project_id: str | None = None
    episode_id: str | None = None
    episode_target_runtime_sec: float | None = None
    episode_remaining_runtime_sec: float | None = None
    act_id: str | None = None
    scene_id: str | None = None
    beat_id: str | None = None
    beat_title: str | None = None
    beat_clip_number: int = 1
    beat_min_clips: int | None = Field(default=None, ge=0)
    beat_target_clips: int | None = Field(default=None, ge=0)
    beat_max_clips: int | None = Field(default=None, ge=0)
    exit_condition: str = ""
    beat_accepted_clips: int = Field(default=0, ge=0)
    remaining_required_events: tuple[str, ...] = ()
    required_event_ids: tuple[str, ...] = ()
    allowed_event_ids_this_clip: tuple[str, ...] = ()
    reserved_event_ids_for_future_clips: tuple[str, ...] = ()
    exit_eligible: bool = False
    previous_actual_ending_state: dict[str, Any] = Field(default_factory=dict)
    current_temporal_state: dict[str, Any] = Field(default_factory=dict)
    future_lighting_arc: dict[str, Any] = Field(default_factory=dict)
    temporal_transition_authorized: bool = False
    dramatic_unit: str = ""
    bridge_allowed: bool = False
    exit_intent: str = ""
    schedule_version: str = ""
    current_scheduled_unit: dict[str, Any] = Field(default_factory=dict)
    remaining_scheduled_units: tuple[dict[str, Any], ...] = ()
    do_not_repeat_unit_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
