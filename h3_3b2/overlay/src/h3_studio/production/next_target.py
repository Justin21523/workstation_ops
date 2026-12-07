"""Authoritative long-form production target resolution."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import Clip, Episode
from h3_studio.domain.enums import WorkflowRole
from h3_studio.production.episode_resume import (
    EpisodeResumeError,
    EpisodeResumePoint,
    actual_ending_state_needs_audit,
    resolve_episode_resume_point,
)
from h3_studio.production.workflow_selection import (
    ResolvedWorkflowSelection,
    resolve_candidate_workflow,
)
from h3_studio.story.authority_service import StoryExecutionAuthority
from h3_studio.story.progress import resolve_story_position_for_next_clip
from h3_studio.workflows.registry import ensure_builtin_workflow_profiles


@dataclass(frozen=True, slots=True)
class NextProductionTarget:
    project_id: uuid.UUID
    episode_id: uuid.UUID
    clip_id: uuid.UUID | None
    clip_index: int
    last_canonical_clip_id: uuid.UUID | None
    last_canonical_candidate_id: uuid.UUID | None
    load_latent_path: str | None
    save_clip_index: int
    production_strategy: str
    actual_ending_state: dict[str, Any]
    selection: ResolvedWorkflowSelection
    story_position: dict[str, Any]
    beat_execution_plan: dict[str, Any]
    runtime_snapshot: dict[str, Any]

    @property
    def role(self) -> WorkflowRole:
        return self.selection.role

    @property
    def target_clip_id(self) -> uuid.UUID | None:
        """Explicit read-model alias; the target may not exist yet."""
        return self.clip_id

    @property
    def target_clip_number(self) -> int:
        return self.clip_index

    def snapshot(self) -> dict[str, Any]:
        return {
            "project_id": str(self.project_id),
            "episode_id": str(self.episode_id),
            "clip_id": str(self.clip_id) if self.clip_id else None,
            "target_clip_id": str(self.target_clip_id) if self.target_clip_id else None,
            "clip_index": self.clip_index,
            "target_clip_number": self.target_clip_number,
            "last_canonical_clip_id": str(self.last_canonical_clip_id) if self.last_canonical_clip_id else None,
            "last_canonical_candidate_id": str(self.last_canonical_candidate_id) if self.last_canonical_candidate_id else None,
            "load_latent_path": self.load_latent_path,
            "save_clip_index": self.save_clip_index,
            "production_strategy": self.production_strategy,
            "workflow_role": self.selection.role.value,
            "workflow_profile": self.selection.profile.key,
            "story_position": self.story_position,
            "beat_execution_plan": self.beat_execution_plan,
            "runtime_snapshot": self.runtime_snapshot,
        }


# Public name used by command/read-model consumers.  Keep the old name as an
# import-compatible alias while all callers converge on one target shape.
ProductionTarget = NextProductionTarget


def resolve_next_production_target(
    session: Session,
    episode_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    runtime_first_enabled: bool,
) -> NextProductionTarget:
    """LF2-R4T-F14-Q3: ``runtime_first_enabled`` is required -- no silent
    default. Resolve it centrally via
    ``core.config.resolve_runtime_first_enabled`` before calling."""
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise EpisodeResumeError("episode does not exist")
    if project_id is not None and episode.project_id != project_id:
        raise EpisodeResumeError("SCOPE_AUTHORITY_MISMATCH: episode does not belong to project")

    point: EpisodeResumePoint = resolve_episode_resume_point(session, episode_id)
    if actual_ending_state_needs_audit(point.actual_ending_state):
        raise EpisodeResumeError(
            "approved actual ending state requires human audit before continuation"
        )
    profiles = ensure_builtin_workflow_profiles(session, episode.project)
    selection = resolve_candidate_workflow(
        episode.project,
        episode,
        clip_index=point.next_clip_index,
        profiles=profiles,
    )
    if any(scene.beats for act in episode.acts for scene in act.scenes):
        story = resolve_story_position_for_next_clip(
            episode, session=session, runtime_first_enabled=runtime_first_enabled
        )
        if story.clip_index != point.next_clip_index:
            raise EpisodeResumeError("STORY_POSITION_CLIP_INDEX_MISMATCH")
    else:
        # Legacy/minimal fixtures may have an approved latent but no authored
        # hierarchy. They remain inspectable for continuity; new production
        # Clip creation still fails closed in the planner boundary.
        story = None
    if story is not None and point.resume_clip_id is not None:
        existing = session.get(Clip, point.resume_clip_id)
        if existing is None or (
            existing.act_id != uuid.UUID(story.act_id)
            or existing.scene_id != uuid.UUID(story.scene_id)
            or existing.beat_id != uuid.UUID(story.beat_id)
        ):
            raise EpisodeResumeError("STORY_POSITION_AUTHORITY_MISMATCH: existing target Clip has stale story scope")

    beat_plan = {}
    if story is not None:
        beat = next(
            (
                beat
                for act in episode.acts
                for scene_item in act.scenes
                for beat in scene_item.beats
                if str(beat.id) == story.beat_id
            ),
            None,
        )
        if beat is not None:
            beat_plan = StoryExecutionAuthority.beat_plan(
                beat, episode.clips, session=session,
                episode=episode, runtime_first_enabled=runtime_first_enabled,
            ).to_dict()

    return NextProductionTarget(
        project_id=episode.project_id,
        episode_id=episode.id,
        clip_id=point.resume_clip_id,
        clip_index=point.next_clip_index,
        last_canonical_clip_id=point.last_canonical_clip_id,
        last_canonical_candidate_id=point.last_canonical_candidate_id,
        load_latent_path=point.canonical_latent_path,
        save_clip_index=point.next_clip_index,
        production_strategy=(
            "START_PRODUCTION" if selection.role is WorkflowRole.START else "CONTINUE_PRODUCTION"
        ),
        actual_ending_state=point.actual_ending_state,
        selection=selection,
        story_position={
            "act_id": story.act_id,
            "scene_id": story.scene_id,
            "beat_id": story.beat_id,
            "beat_clip_number": story.beat_clip_number,
            "accepted_clip_count": story.accepted_clip_count,
            "required_events_satisfied": list(story.required_events_satisfied),
            "required_events_remaining": list(story.required_events_remaining),
            "exit_condition_eligible": story.exit_condition_met,
            "status": story.status,
        } if story is not None else {},
        beat_execution_plan=beat_plan,
        runtime_snapshot={
            "accepted_clip_count": len(
                [clip for clip in episode.clips if clip.status.value == "ACCEPTED"]
            ),
            "target_runtime_sec": float(episode.target_runtime_sec),
            "workflow_profile": selection.profile.key,
            "workflow_role": selection.role.value,
            "video_context": (
                None
                if selection.role is WorkflowRole.START
                else (selection.profile.runtime_config_json or {}).get("video_context", 22)
            ),
            "audio_context": (
                None
                if selection.role is WorkflowRole.START
                else (selection.profile.runtime_config_json or {}).get("audio_context", 22)
            ),
        },
    )


def target_clip(session: Session, target: NextProductionTarget) -> Clip | None:
    return session.get(Clip, target.clip_id) if target.clip_id is not None else None
