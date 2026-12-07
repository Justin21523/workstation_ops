"""Fail-closed reconciliation of a Clip's story-position ownership."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from h3_studio.db.models import Beat, Clip


class StoryPositionReconciliationError(ValueError):
    """Raised when a Clip cannot safely adopt the requested story position."""


@dataclass(frozen=True, slots=True)
class StoryPositionReconciliationResult:
    clip_id: uuid.UUID
    previous_act_id: uuid.UUID | None
    previous_scene_id: uuid.UUID | None
    previous_beat_id: uuid.UUID | None
    act_id: uuid.UUID
    scene_id: uuid.UUID
    beat_id: uuid.UUID
    classification: str
    changed: bool


def _classify_current_position(clip: Clip, target: Beat) -> str:
    current = (clip.act_id, clip.scene_id, clip.beat_id)
    target_ids = (target.scene.act_id, target.scene_id, target.id)
    if current == target_ids:
        return "ALREADY_TARGET_POSITION"
    if any(item is None for item in current):
        return "PARTIAL_POSITION"
    current_act = clip.act
    current_scene = clip.scene
    current_beat = clip.beat
    if (
        current_act is None
        or current_scene is None
        or current_beat is None
        or current_act.episode_id != clip.episode_id
        or current_scene.act_id != current_act.id
        or current_beat.scene_id != current_scene.id
    ):
        return "INVALID_CROSS_EPISODE" if current_act is not None and current_act.episode_id != clip.episode_id else "BROKEN_HIERARCHY"
    return "VALID_SAME_EPISODE"


def reconcile_clip_story_position(
    session: Session,
    *,
    clip_id: uuid.UUID,
    target_beat_id: uuid.UUID,
) -> StoryPositionReconciliationResult:
    """Repair only objectively invalid Clip story-position metadata.

    The target is selected by its Beat identity; Scene, Act, and Episode are
    derived from the persisted hierarchy and must belong to the Clip's own
    Episode.  Accepted/canonical Clips are eligible only for invalid current
    positions, and their render truth is never touched.
    """

    clip = session.get(Clip, clip_id)
    if clip is None:
        raise StoryPositionReconciliationError("clip does not exist")
    target = session.get(Beat, target_beat_id)
    if target is None or target.scene is None or target.scene.act is None:
        raise StoryPositionReconciliationError("target Beat hierarchy is incomplete")
    scene = target.scene
    act = scene.act
    if act.episode_id != clip.episode_id:
        raise StoryPositionReconciliationError(
            "STORY_POSITION_EPISODE_MISMATCH: target hierarchy belongs to another Episode"
        )
    if scene.act_id != act.id or target.scene_id != scene.id:
        raise StoryPositionReconciliationError("STORY_POSITION_HIERARCHY_MISMATCH")

    classification = _classify_current_position(clip, target)
    previous = (clip.act_id, clip.scene_id, clip.beat_id)
    if classification == "ALREADY_TARGET_POSITION":
        return StoryPositionReconciliationResult(
            clip_id=clip.id,
            previous_act_id=previous[0], previous_scene_id=previous[1], previous_beat_id=previous[2],
            act_id=act.id, scene_id=scene.id, beat_id=target.id,
            classification=classification, changed=False,
        )
    if classification == "VALID_SAME_EPISODE":
        raise StoryPositionReconciliationError(
            "STORY_POSITION_REWRITE_FORBIDDEN: valid same-Episode position differs from target"
        )

    # Invalid positions are repairable metadata only. No Candidate/RenderJob
    # or canonical fields are modified; this is the narrow exception for an
    # already accepted Clip whose hierarchy ownership is objectively broken.
    clip.act_id = act.id
    clip.scene_id = scene.id
    clip.beat_id = target.id
    session.flush()
    return StoryPositionReconciliationResult(
        clip_id=clip.id,
        previous_act_id=previous[0], previous_scene_id=previous[1], previous_beat_id=previous[2],
        act_id=act.id, scene_id=scene.id, beat_id=target.id,
        classification=classification, changed=True,
    )


__all__ = [
    "StoryPositionReconciliationError",
    "StoryPositionReconciliationResult",
    "reconcile_clip_story_position",
]
