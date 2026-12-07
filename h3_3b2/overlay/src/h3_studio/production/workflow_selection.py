"""Backend-authoritative workflow-set and role resolution."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Episode, Project, WorkflowProfile, WorkflowSet
from h3_studio.domain.enums import RetryAction, SceneTransitionMode, WorkflowRole
from h3_studio.workflows.manifest import ManifestRegistry
from h3_studio.workflows.registry import (
    WorkflowSetDefinition,
    WorkflowSetRegistry,
    canonical_workflow_set_key,
)


class WorkflowSelectionError(ValueError):
    """Raised when a production candidate cannot resolve one validated role."""


DEFAULT_PRODUCTION_WORKFLOW_SET_KEY = "h3_longform_ref2va_fullref_voicelock_16gb"


@dataclass(frozen=True, slots=True)
class ResolvedWorkflowSelection:
    workflow_set: WorkflowSetDefinition
    role: WorkflowRole
    profile: WorkflowProfile
    source: str


def _get_workflow_set_with_db_fallback(
    key_str: str,
    *,
    session: Session | None = None,
    active_sets: WorkflowSetRegistry,
) -> WorkflowSetDefinition:
    try:
        return active_sets.get(key_str)
    except ValueError as exc:
        if session is not None:
            db_set = session.scalar(
                select(WorkflowSet).where(
                    WorkflowSet.key == key_str,
                    WorkflowSet.is_archived.is_(False),
                )
            )
            if db_set is not None:
                return WorkflowSetDefinition(
                    schema_version=1,
                    key=db_set.key,
                    display_name=db_set.display_name,
                    description=db_set.description or "",
                    validation_state=db_set.validation_state,
                    roles={
                        WorkflowRole.START: db_set.start_profile_key,
                        WorkflowRole.CONTINUE: db_set.continue_profile_key,
                        WorkflowRole.SPEAKER_FIX: db_set.speaker_fix_profile_key,
                    },
                )
        raise exc


def resolve_effective_workflow_set(
    project: Project,
    episode: Episode,
    *,
    session: Session | None = None,
    manifests: ManifestRegistry | None = None,
    sets: WorkflowSetRegistry | None = None,
) -> tuple[WorkflowSetDefinition, str]:
    """Resolve a set with strict new-key precedence and safe legacy fallback."""

    active_manifests = manifests or ManifestRegistry.load_builtin()
    active_sets = sets or WorkflowSetRegistry.load_builtin(active_manifests)
    sources = (
        ("EPISODE", dict(episode.settings_json or {})),
        ("PROJECT", dict(project.settings_json or {})),
    )
    for source, settings in sources:
        if "workflow_set_key" in settings:
            raw_key = settings.get("workflow_set_key")
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise WorkflowSelectionError(f"{source.lower()} workflow set is invalid")
            try:
                target_key = raw_key.strip()
                return _get_workflow_set_with_db_fallback(
                    target_key, session=session, active_sets=active_sets
                ), source
            except ValueError as exc:
                raise WorkflowSelectionError(str(exc)) from exc
    for source, settings in sources:
        legacy = settings.get("workflow_profile")
        if legacy is None:
            continue
        key = canonical_workflow_set_key(str(legacy), sets=active_sets, manifests=active_manifests)
        if key is None:
            raise WorkflowSelectionError(
                f"legacy workflow profile is not production validated: {legacy}"
            )
        try:
            return _get_workflow_set_with_db_fallback(
                key, session=session, active_sets=active_sets
            ), f"{source}_LEGACY_PROFILE"
        except ValueError as exc:
            raise WorkflowSelectionError(str(exc)) from exc
    try:
        return _get_workflow_set_with_db_fallback(
            DEFAULT_PRODUCTION_WORKFLOW_SET_KEY, session=session, active_sets=active_sets
        ), "APPLICATION_DEFAULT"
    except ValueError as exc:
        raise WorkflowSelectionError(
            f"default production workflow set is unavailable: {DEFAULT_PRODUCTION_WORKFLOW_SET_KEY}"
        ) from exc


def role_for_candidate(
    *,
    clip_index: int,
    retry_action: RetryAction | None = None,
    scene_transition_mode: SceneTransitionMode | None = None,
) -> WorkflowRole:
    """Resolve workflow role from typed transition authority, never prose."""
    if clip_index < 1:
        raise WorkflowSelectionError("clip index must be positive")

    # Defense-in-depth: validate scene_transition_mode enum/string
    if scene_transition_mode is not None:
        if isinstance(scene_transition_mode, str):
            try:
                scene_transition_mode = SceneTransitionMode(scene_transition_mode)
            except ValueError as exc:
                raise WorkflowSelectionError(
                    f"invalid scene transition mode: {scene_transition_mode}"
                ) from exc
        elif not isinstance(scene_transition_mode, SceneTransitionMode):
            raise WorkflowSelectionError(
                f"invalid scene transition mode: {scene_transition_mode}"
            )

    if clip_index == 1:
        if retry_action is RetryAction.SPEAKER_FIX_5CTX:
            raise WorkflowSelectionError("Speaker Fix requires a continuation clip")
        if scene_transition_mode in {
            SceneTransitionMode.SAME_SCENE_CONTINUATION,
            SceneTransitionMode.SAME_SCENE_NEW_SHOT,
        }:
            raise WorkflowSelectionError("Clip 1 cannot have a continuation scene transition mode")
        return WorkflowRole.START

    if scene_transition_mode is SceneTransitionMode.NEW_SCENE_REESTABLISH:
        if retry_action is RetryAction.SPEAKER_FIX_5CTX:
            raise WorkflowSelectionError("Speaker Fix is incompatible with NEW_SCENE_REESTABLISH")
        return WorkflowRole.START

    if retry_action is RetryAction.SPEAKER_FIX_5CTX:
        return WorkflowRole.SPEAKER_FIX

    return WorkflowRole.CONTINUE


def resolve_candidate_workflow(
    project: Project,
    episode: Episode,
    *,
    clip_index: int,
    profiles: tuple[WorkflowProfile, ...],
    session: Session | None = None,
    retry_action: RetryAction | None = None,
    scene_transition_mode: SceneTransitionMode | None = None,
    manifests: ManifestRegistry | None = None,
    sets: WorkflowSetRegistry | None = None,
) -> ResolvedWorkflowSelection:
    workflow_set, source = resolve_effective_workflow_set(
        project, episode, session=session, manifests=manifests, sets=sets
    )
    if workflow_set.validation_state not in {
        "PRODUCTION_VALIDATED",
        "PRODUCTION_READY",
        "VALIDATED",
    }:
        raise WorkflowSelectionError(
            f"workflow set is not production validated: {workflow_set.key}"
        )
    role = role_for_candidate(
        clip_index=clip_index, retry_action=retry_action,
        scene_transition_mode=scene_transition_mode,
    )
    profile_key = workflow_set.roles[role]
    profile = next(
        (item for item in profiles if item.is_active and item.key == profile_key),
        None,
    )
    if profile is None:
        raise WorkflowSelectionError(
            f"workflow set role {role.value} has no active materialized profile: {profile_key}"
        )
    return ResolvedWorkflowSelection(
        workflow_set=workflow_set,
        role=role,
        profile=profile,
        source=source,
    )
