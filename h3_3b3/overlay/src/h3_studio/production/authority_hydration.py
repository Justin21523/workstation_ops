"""Typed coordination of the pre-plan and post-ClipSpec authority stages.

The individual story, reference, workflow, and ending resolvers remain the
single sources of truth.  This module only makes the stage boundary explicit
so callers cannot accidentally run the post-ClipSpec contract against a
planner packet that has not yet been produced.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from h3_studio.db.models import Episode
from h3_studio.planning.schemas import ClipSpec, PlannedEndingState, StoryPacket
from h3_studio.production.ending_state import (
    build_planned_ending_state,
    validate_planned_ending_state,
)
from h3_studio.production.production_context import build_production_context
from h3_studio.story.packet import build_story_packet_context


class ProductionAuthorityHydrationError(ValueError):
    """Raised when a required authority stage cannot be resolved."""


class HydratedProductionAuthority(BaseModel):
    """Immutable, typed hand-off between planning and candidate preparation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stage: Literal["PRE_PLAN", "POST_CLIPSPEC"]
    story_packet: StoryPacket
    production_context: dict[str, Any] = Field(default_factory=dict)
    clip_spec: ClipSpec | None = None
    planned_ending_state: PlannedEndingState | None = None


def _blocking_context_codes(context: dict[str, Any]) -> list[str]:
    return [
        str(item.get("code"))
        for item in context.get("checks", [])
        if item.get("status") in {"BLOCKED", "ERROR"}
        # Resource availability is represented as warnings/transition states
        # before planning; any actual authority blocker remains fail-closed.
    ]


def hydrate_pre_plan_authority(
    session: Session,
    episode_id: uuid.UUID,
    *,
    runtime: dict[str, Any] | None = None,
    application_settings: Any | None = None,
) -> HydratedProductionAuthority:
    """Resolve the complete typed authority needed before a planner call."""

    context = build_production_context(
        session,
        episode_id,
        runtime=runtime,
        application_settings=application_settings,
    )
    blockers = _blocking_context_codes(context)
    if blockers:
        raise ProductionAuthorityHydrationError(
            "PRE_PLAN_AUTHORITY_BLOCKED: " + ", ".join(blockers)
        )
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise ProductionAuthorityHydrationError("episode does not exist")
    try:
        packet = StoryPacket.model_validate(
            build_story_packet_context(episode, runtime_first_enabled=False)
        )
    except Exception as exc:
        raise ProductionAuthorityHydrationError(
            f"PRE_PLAN_STORY_PACKET_INVALID: {type(exc).__name__}: {exc}"
        ) from exc
    return HydratedProductionAuthority(
        stage="PRE_PLAN", story_packet=packet, production_context=context
    )


def hydrate_post_clipspec_authority(
    pre_plan: HydratedProductionAuthority,
    clip_spec: ClipSpec,
) -> HydratedProductionAuthority:
    """Attach ClipSpec-owned ending authority after planner validation."""

    if pre_plan.stage != "PRE_PLAN":
        raise ProductionAuthorityHydrationError(
            "POST_CLIPSPEC_REQUIRES_PRE_PLAN_AUTHORITY"
        )
    errors = validate_planned_ending_state(clip_spec, pre_plan.story_packet)
    ending_raw: Any
    if errors:
        try:
            ending_raw = build_planned_ending_state(clip_spec, pre_plan.story_packet)
        except Exception as exc:
            raise ProductionAuthorityHydrationError(
                "POST_CLIPSPEC_ENDING_INVALID: " + "; ".join(errors)
            ) from exc
    else:
        ending_raw = clip_spec.planned_ending_state or build_planned_ending_state(
            clip_spec, pre_plan.story_packet
        )
    ending = PlannedEndingState.model_validate(
        ending_raw.model_dump(mode="json") if isinstance(ending_raw, PlannedEndingState) else ending_raw
    )
    normalized = clip_spec.model_copy(update={"planned_ending_state": ending})
    final_errors = validate_planned_ending_state(normalized, pre_plan.story_packet)
    if final_errors:
        raise ProductionAuthorityHydrationError(
            "POST_CLIPSPEC_ENDING_INVALID: " + "; ".join(final_errors)
        )
    return HydratedProductionAuthority(
        stage="POST_CLIPSPEC",
        story_packet=pre_plan.story_packet,
        production_context=pre_plan.production_context,
        clip_spec=normalized,
        planned_ending_state=ending,
    )


__all__ = [
    "HydratedProductionAuthority",
    "ProductionAuthorityHydrationError",
    "hydrate_post_clipspec_authority",
    "hydrate_pre_plan_authority",
]
