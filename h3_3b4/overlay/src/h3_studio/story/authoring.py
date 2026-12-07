from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal, cast

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from h3_studio.db.models import (
    Act,
    Beat,
    Clip,
    Episode,
    Scene,
    StoryStructureRevision,
)
from h3_studio.domain.enums import ClipStatus

NodeKind = Literal["ACT", "SCENE", "BEAT"]


class StoryAuthoringError(ValueError):
    pass


class StoryRevisionConflict(StoryAuthoringError):
    pass


def removal_policy(clips: Sequence[Clip]) -> str:
    """Return the safe operation the authoring UI may offer for a node."""
    if not clips:
        return "DELETE_ALLOWED"
    if any(clip.canonical_candidate_id or clip.candidates for clip in clips):
        return "ARCHIVE_ONLY"
    if all(clip.status is ClipStatus.PLANNED for clip in clips):
        return "CONFIRM_REQUIRED"
    return "ARCHIVE_ONLY"


def current_revision(session: Session, episode_id: uuid.UUID) -> int:
    return int(
        session.scalar(
            select(func.max(StoryStructureRevision.revision_number)).where(
                StoryStructureRevision.episode_id == episode_id
            )
        )
        or 0
    )


def assert_expected_revision(session: Session, episode_id: uuid.UUID, expected: int) -> None:
    actual = current_revision(session, episode_id)
    if actual != expected:
        raise StoryRevisionConflict(
            f"story structure changed; expected revision {expected}, found {actual}"
        )


def structure_snapshot(
    session: Session, episode: Episode, *, include_archived: bool = True
) -> dict[str, Any]:
    clips_by_beat: dict[uuid.UUID, list[Clip]] = {}
    for clip in episode.clips:
        if clip.beat_id:
            clips_by_beat.setdefault(clip.beat_id, []).append(clip)
    acts: list[dict[str, Any]] = []
    for act in sorted(episode.acts, key=lambda item: item.sequence_number):
        if act.archived_at and not include_archived:
            continue
        scenes: list[dict[str, Any]] = []
        act_clips: list[Clip] = []
        for scene in sorted(act.scenes, key=lambda item: item.sequence_number):
            if scene.archived_at and not include_archived:
                continue
            beats: list[dict[str, Any]] = []
            scene_clips: list[Clip] = []
            for beat in sorted(scene.beats, key=lambda item: item.sequence_number):
                if beat.archived_at and not include_archived:
                    continue
                beat_clips = clips_by_beat.get(beat.id, [])
                scene_clips.extend(beat_clips)
                beats.append(
                    {
                        "id": str(beat.id),
                        "sequence_number": beat.sequence_number,
                        "title": beat.title,
                        "entry_state": dict(beat.entry_state_json or {}),
                        "trigger": beat.trigger,
                        "required_events": list(beat.required_events_json or []),
                        "emotional_change": dict(beat.emotional_change_json or {}),
                        "exit_state": dict(beat.exit_state_json or {}),
                        "next_story_pressure": beat.next_story_pressure,
                        "min_clip_budget": beat.min_clip_budget,
                        "target_clip_budget": beat.target_clip_budget,
                        "max_clip_budget": beat.max_clip_budget,
                        "exit_condition": beat.exit_condition,
                        "objective": beat.objective,
                        "character_change": beat.character_change,
                        "dialogue_intent": beat.dialogue_intent,
                        "visual_intent": beat.visual_intent,
                        "notes": beat.notes,
                        "status": beat.status.value,
                        "archived_at": beat.archived_at.isoformat() if beat.archived_at else None,
                        "removal_policy": removal_policy(beat_clips),
                        "clips": [
                            {
                                "id": str(clip.id),
                                "clip_index": clip.clip_index,
                                "status": clip.status.value,
                                "candidate_count": len(clip.candidates),
                                "canonical_candidate_id": (
                                    str(clip.canonical_candidate_id)
                                    if clip.canonical_candidate_id
                                    else None
                                ),
                            }
                            for clip in sorted(
                                clips_by_beat.get(beat.id, []),
                                key=lambda item: item.clip_index,
                            )
                        ],
                    }
                )
            scenes.append(
                {
                    "id": str(scene.id),
                    "sequence_number": scene.sequence_number,
                    "title": scene.title,
                    "location": scene.location,
                    "purpose": scene.purpose,
                    "goal": scene.goal,
                    "conflict": scene.conflict,
                    "participants": list(scene.participants_json or []),
                    "entry_state": dict(scene.entry_state_json or {}),
                    "required_exit_state": dict(scene.required_exit_state_json or {}),
                    "camera_profile": scene.camera_profile,
                    "dialogue_density": scene.dialogue_density,
                    "target_runtime_sec": scene.target_runtime_sec,
                    "estimated_clip_budget": scene.estimated_clip_budget,
                    "entry_transition": scene.entry_transition,
                    "exit_transition": scene.exit_transition,
                    "transition": dict(scene.transition_json or {}),
                    "notes": scene.notes,
                    "status": scene.status.value,
                    "archived_at": scene.archived_at.isoformat() if scene.archived_at else None,
                    "removal_policy": removal_policy(scene_clips),
                    "beats": beats,
                }
            )
            act_clips.extend(scene_clips)
        acts.append(
            {
                "id": str(act.id),
                "sequence_number": act.sequence_number,
                "title": act.title,
                "purpose": act.purpose,
                "dramatic_function": act.dramatic_function,
                "target_runtime_sec": act.target_runtime_sec,
                "entry_state": dict(act.entry_state_json or {}),
                "exit_state": dict(act.exit_state_json or {}),
                "notes": act.notes,
                "status": act.status.value,
                "archived_at": act.archived_at.isoformat() if act.archived_at else None,
                "removal_policy": removal_policy(act_clips),
                "scenes": scenes,
            }
        )
    return {
        "episode_id": str(episode.id),
        "revision": current_revision(session, episode.id),
        "target_runtime_sec": episode.target_runtime_sec,
        "acts": acts,
    }


def record_revision(
    session: Session,
    episode: Episode,
    *,
    change_type: str,
    actor: str,
    source: str,
    idempotency_key: str,
    affected_ids: Sequence[uuid.UUID | str],
    before: dict[str, Any],
) -> StoryStructureRevision:
    existing = session.scalar(
        select(StoryStructureRevision).where(
            StoryStructureRevision.episode_id == episode.id,
            StoryStructureRevision.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing
    revision = StoryStructureRevision(
        episode=episode,
        revision_number=current_revision(session, episode.id) + 1,
        actor=actor,
        source=source,
        change_type=change_type,
        affected_ids_json=[str(value) for value in affected_ids],
        before_snapshot_json=before,
        after_snapshot_json={},
        idempotency_key=idempotency_key,
    )
    session.add(revision)
    session.flush()
    revision.after_snapshot_json = structure_snapshot(session, episode)
    return revision


def get_node(session: Session, kind: NodeKind, node_id: uuid.UUID) -> Act | Scene | Beat:
    node: Act | Scene | Beat | None
    if kind == "ACT":
        node = session.get(Act, node_id)
    elif kind == "SCENE":
        node = session.get(Scene, node_id)
    else:
        node = session.get(Beat, node_id)
    if node is None:
        raise StoryAuthoringError("story node does not exist")
    return node


def node_episode(node: Act | Scene | Beat) -> Episode:
    if isinstance(node, Act):
        return node.episode
    if isinstance(node, Scene):
        return node.act.episode
    return node.scene.act.episode


def descendant_ids(
    node: Act | Scene | Beat,
) -> tuple[list[uuid.UUID], list[uuid.UUID], list[uuid.UUID]]:
    if isinstance(node, Act):
        scenes = list(node.scenes)
        beats = [beat for scene in scenes for beat in scene.beats]
        return [node.id], [scene.id for scene in scenes], [beat.id for beat in beats]
    if isinstance(node, Scene):
        return [], [node.id], [beat.id for beat in node.beats]
    return [], [], [node.id]


def deletion_impact(session: Session, kind: NodeKind, node_id: uuid.UUID) -> dict[str, Any]:
    node = get_node(session, kind, node_id)
    episode = node_episode(node)
    act_ids, scene_ids, beat_ids = descendant_ids(node)
    predicates = []
    if act_ids:
        predicates.append(Clip.act_id.in_(act_ids))
    if scene_ids:
        predicates.append(Clip.scene_id.in_(scene_ids))
    if beat_ids:
        predicates.append(Clip.beat_id.in_(beat_ids))
    clips = (
        list(session.scalars(select(Clip).where(Clip.episode_id == episode.id, or_(*predicates))))
        if predicates
        else []
    )
    candidate_ids = [candidate.id for clip in clips for candidate in clip.candidates]
    canonical_ids = [
        clip.canonical_candidate_id for clip in clips if clip.canonical_candidate_id is not None
    ]
    policy = removal_policy(clips)
    payload: dict[str, Any] = {
        "node_kind": kind,
        "node_id": str(node_id),
        "structure_revision": current_revision(session, episode.id),
        "affected_scenes": [str(value) for value in scene_ids],
        "affected_beats": [str(value) for value in beat_ids],
        "affected_clips": [str(clip.id) for clip in clips],
        "affected_candidates": [str(value) for value in candidate_ids],
        "canonical_candidates": [str(value) for value in canonical_ids],
        "canonical_impact": bool(canonical_ids),
        "policy": policy,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload["impact_fingerprint"] = hashlib.sha256(encoded).hexdigest()
    return payload


def archive_node(node: Act | Scene | Beat, actor: str) -> list[uuid.UUID]:
    now = datetime.now(UTC)
    affected: list[uuid.UUID] = []
    if isinstance(node, Act):
        nodes: list[Act | Scene | Beat] = [
            node,
            *node.scenes,
            *(beat for scene in node.scenes for beat in scene.beats),
        ]
    elif isinstance(node, Scene):
        nodes = [node, *node.beats]
    else:
        nodes = [node]
    for item in nodes:
        item.archived_at = now
        item.archived_by = actor
        affected.append(item.id)
    return affected


def renumber(nodes: Sequence[Act | Scene | Beat]) -> None:
    # Avoid SQLite unique collisions while preserving positive CHECK constraints.
    temporary_base = max((node.sequence_number for node in nodes), default=0) + len(nodes) + 1
    for index, node in enumerate(nodes, start=1):
        node.sequence_number = temporary_base + index
    session = Session.object_session(nodes[0]) if nodes else None
    if session is not None:
        session.flush()
    for index, node in enumerate(nodes, start=1):
        node.sequence_number = index


def delete_node(session: Session, node: Act | Scene | Beat, impact: dict[str, Any]) -> list[str]:
    if impact["policy"] == "ARCHIVE_ONLY":
        raise StoryAuthoringError("story node has production dependencies and can only be archived")
    clip_ids = [uuid.UUID(value) for value in impact["affected_clips"]]
    if clip_ids:
        clips = list(session.scalars(select(Clip).where(Clip.id.in_(clip_ids))))
        for clip in clips:
            session.delete(clip)
    affected = [str(node.id), *impact["affected_scenes"], *impact["affected_beats"]]
    if isinstance(node, Act):
        siblings: list[Act | Scene | Beat] = [
            item for item in node.episode.acts if item.id != node.id
        ]
        node.episode.acts.remove(node)
    elif isinstance(node, Scene):
        siblings = cast(
            list[Act | Scene | Beat],
            [item for item in node.act.scenes if item.id != node.id],
        )
        node.act.scenes.remove(node)
    else:
        siblings = cast(
            list[Act | Scene | Beat],
            [item for item in node.scene.beats if item.id != node.id],
        )
        node.scene.beats.remove(node)
    session.delete(node)
    session.flush()
    renumber(sorted(siblings, key=lambda item: item.sequence_number))
    return affected
