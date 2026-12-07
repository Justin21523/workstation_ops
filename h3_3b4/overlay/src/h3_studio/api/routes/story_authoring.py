from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.db.models import Act, Beat, Episode, Scene, StoryStructureRevision
from h3_studio.domain.enums import SceneTransitionMode
from h3_studio.story.authoring import (
    NodeKind,
    StoryAuthoringError,
    StoryRevisionConflict,
    archive_node,
    assert_expected_revision,
    current_revision,
    delete_node,
    deletion_impact,
    get_node,
    node_episode,
    record_revision,
    renumber,
    structure_snapshot,
)
from h3_studio.story.schemas import (
    EpisodeBible,
    EpisodeBibleDraft,
    EpisodeBibleValidation,
)
from h3_studio.story.speech_authority import SpeechRequirement, set_beat_speech_requirement
from h3_studio.story.temporal import validate_scene_transition_payload

router = APIRouter(prefix="/story", tags=["story-authoring"])


def _validate_scene_transition(value: dict[str, Any] | None) -> dict[str, Any]:
    return validate_scene_transition_payload(value)


class MutationMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_revision: int = Field(ge=0)
    idempotency_key: str = Field(min_length=1, max_length=240)


class ActCreate(MutationMeta):
    title: str = Field(min_length=1)
    purpose: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    exit_state: dict[str, Any] = Field(default_factory=dict)
    dramatic_function: str | None = None
    notes: str | None = None


class ActUpdate(MutationMeta):
    title: str | None = Field(default=None, min_length=1)
    purpose: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    entry_state: dict[str, Any] | None = None
    exit_state: dict[str, Any] | None = None
    dramatic_function: str | None = None
    notes: str | None = None


class SceneCreate(MutationMeta):
    title: str = Field(min_length=1)
    location: str | None = None
    purpose: str | None = None
    goal: str | None = None
    conflict: str | None = None
    entry_state: dict[str, Any] = Field(default_factory=dict)
    required_exit_state: dict[str, Any] = Field(default_factory=dict)
    camera_profile: str | None = None
    dialogue_density: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    estimated_clip_budget: int | None = Field(default=None, ge=0)
    participants: list[str] = Field(default_factory=list)
    entry_transition: str | None = None
    exit_transition: str | None = None
    transition: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None

    _transition_enum = field_validator("transition")(_validate_scene_transition)


class SceneUpdate(MutationMeta):
    title: str | None = Field(default=None, min_length=1)
    location: str | None = None
    purpose: str | None = None
    goal: str | None = None
    conflict: str | None = None
    entry_state: dict[str, Any] | None = None
    required_exit_state: dict[str, Any] | None = None
    camera_profile: str | None = None
    dialogue_density: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    estimated_clip_budget: int | None = Field(default=None, ge=0)
    participants: list[str] | None = None
    entry_transition: str | None = None
    exit_transition: str | None = None
    transition: dict[str, Any] | None = None
    target_act_id: uuid.UUID | None = None
    notes: str | None = None

    _transition_enum = field_validator("transition")(_validate_scene_transition)


class BeatCreate(MutationMeta):
    title: str = Field(min_length=1)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    trigger: str | None = None
    required_events: list[Any] = Field(default_factory=list)
    emotional_change: dict[str, Any] = Field(default_factory=dict)
    exit_state: dict[str, Any] = Field(default_factory=dict)
    next_story_pressure: str | None = None
    min_clip_budget: int = Field(default=3, ge=0)
    target_clip_budget: int = Field(default=5, ge=0)
    max_clip_budget: int = Field(default=7, ge=0)
    exit_condition: str | None = None
    objective: str | None = None
    character_change: str | None = None
    dialogue_intent: str | None = None
    visual_intent: str | None = None
    notes: str | None = None
    speech_requirement: SpeechRequirement | None = None


class BeatUpdate(MutationMeta):
    title: str | None = Field(default=None, min_length=1)
    entry_state: dict[str, Any] | None = None
    trigger: str | None = None
    required_events: list[Any] | None = None
    emotional_change: dict[str, Any] | None = None
    exit_state: dict[str, Any] | None = None
    next_story_pressure: str | None = None
    min_clip_budget: int | None = Field(default=None, ge=0)
    target_clip_budget: int | None = Field(default=None, ge=0)
    max_clip_budget: int | None = Field(default=None, ge=0)
    exit_condition: str | None = None
    objective: str | None = None
    character_change: str | None = None
    dialogue_intent: str | None = None
    visual_intent: str | None = None
    target_scene_id: uuid.UUID | None = None
    notes: str | None = None
    speech_requirement: SpeechRequirement | None = None


class ReorderRequest(MutationMeta):
    ordered_ids: list[uuid.UUID] = Field(min_length=1)


class DeleteRequest(MutationMeta):
    impact_fingerprint: str = Field(min_length=64, max_length=64)


class BibleDraftUpdate(MutationMeta):
    bible: EpisodeBibleDraft


class StoryStructureResponse(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)
    episode_id: str
    revision: int
    target_runtime_sec: int
    acts: list[dict[str, Any]]


class BibleDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    episode_id: uuid.UUID
    revision: int
    bible: EpisodeBibleDraft
    validation: EpisodeBibleValidation


def _factory(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.session_factory)


def _actor(request: Request) -> tuple[str, str]:
    return (
        request.headers.get("x-h3-actor-id") or "desktop-operator",
        request.headers.get("x-h3-source") or "DESKTOP",
    )


def _episode(session: Session, episode_id: uuid.UUID) -> Episode:
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="episode does not exist")
    return episode


def _existing(session: Session, episode_id: uuid.UUID, key: str) -> bool:
    return (
        session.scalar(
            select(StoryStructureRevision.id).where(
                StoryStructureRevision.episode_id == episode_id,
                StoryStructureRevision.idempotency_key == key,
            )
        )
        is not None
    )


def _validation(draft: EpisodeBibleDraft) -> EpisodeBibleValidation:
    try:
        EpisodeBible.model_validate(draft.model_dump())
    except ValidationError as exc:
        return EpisodeBibleValidation(
            ready_for_planning=False,
            errors=tuple(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in exc.errors()
            ),
        )
    return EpisodeBibleValidation(ready_for_planning=True)


def _draft(episode: Episode) -> EpisodeBibleDraft:
    raw = dict(episode.bible_json or {})
    if "hard_story_rules" not in raw and "hard_rules" in raw:
        raw["hard_story_rules"] = raw.pop("hard_rules")
    raw.setdefault("title", episode.title)
    raw.setdefault("target_runtime_sec", episode.target_runtime_sec)
    return EpisodeBibleDraft.model_validate(raw)


def _finish(
    session: Session,
    episode: Episode,
    *,
    meta: MutationMeta,
    request: Request,
    change_type: str,
    affected: Sequence[uuid.UUID | str],
    before: dict[str, Any],
) -> StoryStructureResponse:
    actor, source = _actor(request)
    record_revision(
        session,
        episode,
        change_type=change_type,
        actor=actor,
        source=source,
        idempotency_key=meta.idempotency_key,
        affected_ids=affected,
        before=before,
    )
    session.commit()
    return StoryStructureResponse.model_validate(structure_snapshot(session, episode))


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, StoryRevisionConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/episodes/{episode_id}/structure", response_model=StoryStructureResponse)
def get_structure(
    episode_id: uuid.UUID, request: Request, include_archived: bool = False
) -> StoryStructureResponse:
    with _factory(request)() as session:
        return StoryStructureResponse.model_validate(
            structure_snapshot(
                session, _episode(session, episode_id), include_archived=include_archived
            )
        )


@router.post("/episodes/{episode_id}/acts", response_model=StoryStructureResponse)
def create_act(
    episode_id: uuid.UUID, payload: ActCreate, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        episode = _episode(session, episode_id)
        if _existing(session, episode.id, payload.idempotency_key):
            return StoryStructureResponse.model_validate(structure_snapshot(session, episode))
        try:
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            act = Act(
                episode=episode,
                sequence_number=len(episode.acts) + 1,
                title=payload.title.strip(),
                purpose=payload.purpose,
                target_runtime_sec=payload.target_runtime_sec,
                entry_state_json=payload.entry_state,
                exit_state_json=payload.exit_state,
                dramatic_function=payload.dramatic_function,
                notes=payload.notes,
            )
            session.add(act)
            session.flush()
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="ACT_CREATED",
                affected=[act.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.patch("/acts/{act_id}", response_model=StoryStructureResponse)
def update_act(act_id: uuid.UUID, payload: ActUpdate, request: Request) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            act = cast(Act, get_node(session, "ACT", act_id))
            episode = act.episode
            if _existing(session, episode.id, payload.idempotency_key):
                return StoryStructureResponse.model_validate(structure_snapshot(session, episode))
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            for key, value in (
                ("title", payload.title),
                ("purpose", payload.purpose),
                ("target_runtime_sec", payload.target_runtime_sec),
                ("dramatic_function", payload.dramatic_function),
                ("notes", payload.notes),
            ):
                if key in payload.model_fields_set:
                    setattr(
                        act,
                        key,
                        value.strip() if key == "title" and isinstance(value, str) else value,
                    )
            if payload.entry_state is not None:
                act.entry_state_json = payload.entry_state
            if payload.exit_state is not None:
                act.exit_state_json = payload.exit_state
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="ACT_UPDATED",
                affected=[act.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/acts/{act_id}/duplicate", response_model=StoryStructureResponse)
def duplicate_act(
    act_id: uuid.UUID, payload: MutationMeta, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            source = cast(Act, get_node(session, "ACT", act_id))
            episode = source.episode
            if _existing(session, episode.id, payload.idempotency_key):
                return StoryStructureResponse.model_validate(structure_snapshot(session, episode))
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            clone = Act(
                episode=episode,
                sequence_number=len(episode.acts) + 1,
                title=f"{source.title} Copy",
                purpose=source.purpose,
                target_runtime_sec=source.target_runtime_sec,
                entry_state_json=dict(source.entry_state_json),
                exit_state_json=dict(source.exit_state_json),
            )
            session.add(clone)
            session.flush()
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="ACT_DUPLICATED",
                affected=[source.id, clone.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/episodes/{episode_id}/acts/reorder", response_model=StoryStructureResponse)
def reorder_acts(
    episode_id: uuid.UUID, payload: ReorderRequest, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        episode = _episode(session, episode_id)
        try:
            assert_expected_revision(session, episode.id, payload.expected_revision)
            active = [item for item in episode.acts if item.archived_at is None]
            if set(payload.ordered_ids) != {item.id for item in active}:
                raise StoryAuthoringError("ordered_ids must contain every active Act exactly once")
            before = structure_snapshot(session, episode)
            by_id = {item.id: item for item in active}
            renumber([by_id[item] for item in payload.ordered_ids])
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="ACTS_REORDERED",
                affected=list(payload.ordered_ids),
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/acts/{act_id}/scenes", response_model=StoryStructureResponse)
def create_scene(
    act_id: uuid.UUID, payload: SceneCreate, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            act = cast(Act, get_node(session, "ACT", act_id))
            episode = act.episode
            if _existing(session, episode.id, payload.idempotency_key):
                return StoryStructureResponse.model_validate(structure_snapshot(session, episode))
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            scene = Scene(
                act=act,
                sequence_number=len(act.scenes) + 1,
                title=payload.title.strip(),
                location=payload.location,
                purpose=payload.purpose,
                goal=payload.goal,
                conflict=payload.conflict,
                entry_state_json=payload.entry_state,
                required_exit_state_json=payload.required_exit_state,
                camera_profile=payload.camera_profile,
                dialogue_density=payload.dialogue_density,
                target_runtime_sec=payload.target_runtime_sec,
                estimated_clip_budget=payload.estimated_clip_budget,
                participants_json=payload.participants,
                entry_transition=payload.entry_transition,
                exit_transition=payload.exit_transition,
                transition_json=payload.transition,
                notes=payload.notes,
            )
            session.add(scene)
            session.flush()
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="SCENE_CREATED",
                affected=[scene.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.patch("/scenes/{scene_id}", response_model=StoryStructureResponse)
def update_scene(
    scene_id: uuid.UUID, payload: SceneUpdate, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            scene = cast(Scene, get_node(session, "SCENE", scene_id))
            episode = scene.act.episode
            if _existing(session, episode.id, payload.idempotency_key):
                return StoryStructureResponse.model_validate(structure_snapshot(session, episode))
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            affected = [scene.id]
            if payload.target_act_id and payload.target_act_id != scene.act_id:
                target = session.get(Act, payload.target_act_id)
                if target is None or target.episode_id != episode.id:
                    raise StoryAuthoringError("target Act does not belong to Episode")
                old = scene.act
                scene.act = target
                scene.sequence_number = len(target.scenes) + 1
                renumber(
                    sorted(
                        [item for item in old.scenes if item.id != scene.id],
                        key=lambda item: item.sequence_number,
                    )
                )
                affected.append(target.id)
            mapping = {
                "title": payload.title,
                "location": payload.location,
                "purpose": payload.purpose,
                "goal": payload.goal,
                "conflict": payload.conflict,
                "camera_profile": payload.camera_profile,
                "dialogue_density": payload.dialogue_density,
                "target_runtime_sec": payload.target_runtime_sec,
                "estimated_clip_budget": payload.estimated_clip_budget,
                "participants_json": payload.participants,
                "entry_transition": payload.entry_transition,
                "exit_transition": payload.exit_transition,
                "notes": payload.notes,
            }
            for key, value in mapping.items():
                if key in payload.model_fields_set:
                    setattr(
                        scene,
                        key,
                        value.strip() if key == "title" and isinstance(value, str) else value,
                    )
            if payload.entry_state is not None:
                scene.entry_state_json = payload.entry_state
            if payload.required_exit_state is not None:
                scene.required_exit_state_json = payload.required_exit_state
            if payload.transition is not None:
                scene.transition_json = payload.transition
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="SCENE_UPDATED",
                affected=affected,
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/scenes/{scene_id}/duplicate", response_model=StoryStructureResponse)
def duplicate_scene(
    scene_id: uuid.UUID, payload: MutationMeta, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            source = cast(Scene, get_node(session, "SCENE", scene_id))
            episode = source.act.episode
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            source_transition = validate_scene_transition_payload(source.transition_json)
            clone_transition = dict(source_transition)
            if clone_transition.get("execution_transition") in (
                SceneTransitionMode.SAME_SCENE_CONTINUATION.value,
                SceneTransitionMode.SAME_SCENE_NEW_SHOT.value,
            ):
                # A duplicated scene is a distinct scene entity; it cannot continue a different scene.
                # Normalize explicit transition to NEW_SCENE_REESTABLISH.
                clone_transition["execution_transition"] = SceneTransitionMode.NEW_SCENE_REESTABLISH.value

            clone = Scene(
                act=source.act,
                sequence_number=len(source.act.scenes) + 1,
                title=f"{source.title} Copy",
                location=source.location,
                purpose=source.purpose,
                goal=source.goal,
                conflict=source.conflict,
                entry_state_json=dict(source.entry_state_json),
                required_exit_state_json=dict(source.required_exit_state_json),
                camera_profile=source.camera_profile,
                dialogue_density=source.dialogue_density,
                target_runtime_sec=source.target_runtime_sec,
                estimated_clip_budget=source.estimated_clip_budget,
                transition_json=clone_transition,
            )
            session.add(clone)
            session.flush()
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="SCENE_DUPLICATED",
                affected=[source.id, clone.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/acts/{act_id}/scenes/reorder", response_model=StoryStructureResponse)
def reorder_scenes(
    act_id: uuid.UUID, payload: ReorderRequest, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            act = cast(Act, get_node(session, "ACT", act_id))
            episode = act.episode
            assert_expected_revision(session, episode.id, payload.expected_revision)
            active = [item for item in act.scenes if item.archived_at is None]
            if set(payload.ordered_ids) != {item.id for item in active}:
                raise StoryAuthoringError(
                    "ordered_ids must contain every active Scene exactly once"
                )
            before = structure_snapshot(session, episode)
            by_id = {item.id: item for item in active}
            renumber([by_id[item] for item in payload.ordered_ids])
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="SCENES_REORDERED",
                affected=list(payload.ordered_ids),
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/scenes/{scene_id}/beats", response_model=StoryStructureResponse)
def create_beat(
    scene_id: uuid.UUID, payload: BeatCreate, request: Request
) -> StoryStructureResponse:
    if not payload.min_clip_budget <= payload.target_clip_budget <= payload.max_clip_budget:
        raise HTTPException(status_code=422, detail="Beat clip budgets must be ordered")
    with _factory(request)() as session:
        try:
            scene = cast(Scene, get_node(session, "SCENE", scene_id))
            episode = scene.act.episode
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            beat = Beat(
                scene=scene,
                sequence_number=len(scene.beats) + 1,
                title=payload.title.strip(),
                entry_state_json=set_beat_speech_requirement(
                    payload.entry_state, payload.speech_requirement
                ),
                trigger=payload.trigger,
                required_events_json=payload.required_events,
                emotional_change_json=payload.emotional_change,
                exit_state_json=payload.exit_state,
                next_story_pressure=payload.next_story_pressure,
                min_clip_budget=payload.min_clip_budget,
                target_clip_budget=payload.target_clip_budget,
                max_clip_budget=payload.max_clip_budget,
                exit_condition=payload.exit_condition,
                objective=payload.objective,
                character_change=payload.character_change,
                dialogue_intent=payload.dialogue_intent,
                visual_intent=payload.visual_intent,
                notes=payload.notes,
            )
            session.add(beat)
            session.flush()
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="BEAT_CREATED",
                affected=[beat.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.patch("/beats/{beat_id}", response_model=StoryStructureResponse)
def update_beat(
    beat_id: uuid.UUID, payload: BeatUpdate, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            beat = cast(Beat, get_node(session, "BEAT", beat_id))
            episode = beat.scene.act.episode
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            affected = [beat.id]
            if payload.target_scene_id and payload.target_scene_id != beat.scene_id:
                target = session.get(Scene, payload.target_scene_id)
                if target is None or target.act.episode_id != episode.id:
                    raise StoryAuthoringError("target Scene does not belong to Episode")
                old = beat.scene
                beat.scene = target
                beat.sequence_number = len(target.beats) + 1
                renumber(
                    sorted(
                        [item for item in old.beats if item.id != beat.id],
                        key=lambda item: item.sequence_number,
                    )
                )
                affected.append(target.id)
            mapping = {
                "title": payload.title,
                "trigger": payload.trigger,
                "next_story_pressure": payload.next_story_pressure,
                "min_clip_budget": payload.min_clip_budget,
                "target_clip_budget": payload.target_clip_budget,
                "max_clip_budget": payload.max_clip_budget,
                "exit_condition": payload.exit_condition,
                "objective": payload.objective,
                "character_change": payload.character_change,
                "dialogue_intent": payload.dialogue_intent,
                "visual_intent": payload.visual_intent,
                "notes": payload.notes,
            }
            for key, value in mapping.items():
                if key in payload.model_fields_set:
                    setattr(
                        beat,
                        key,
                        value.strip() if key == "title" and isinstance(value, str) else value,
                    )
            if payload.entry_state is not None:
                beat.entry_state_json = set_beat_speech_requirement(
                    payload.entry_state, payload.speech_requirement
                )
            elif payload.speech_requirement is not None:
                beat.entry_state_json = set_beat_speech_requirement(
                    beat.entry_state_json, payload.speech_requirement
                )
            if payload.required_events is not None:
                beat.required_events_json = payload.required_events
            if payload.emotional_change is not None:
                beat.emotional_change_json = payload.emotional_change
            if payload.exit_state is not None:
                beat.exit_state_json = payload.exit_state
            for key, value in (
                ("objective", payload.objective),
                ("character_change", payload.character_change),
                ("dialogue_intent", payload.dialogue_intent),
                ("visual_intent", payload.visual_intent),
            ):
                if key in payload.model_fields_set:
                    setattr(beat, key, value)
            if not beat.min_clip_budget <= beat.target_clip_budget <= beat.max_clip_budget:
                raise StoryAuthoringError("Beat clip budgets must be ordered")
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="BEAT_UPDATED",
                affected=affected,
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/beats/{beat_id}/duplicate", response_model=StoryStructureResponse)
def duplicate_beat(
    beat_id: uuid.UUID, payload: MutationMeta, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            source = cast(Beat, get_node(session, "BEAT", beat_id))
            episode = source.scene.act.episode
            assert_expected_revision(session, episode.id, payload.expected_revision)
            before = structure_snapshot(session, episode)
            clone = Beat(
                scene=source.scene,
                sequence_number=len(source.scene.beats) + 1,
                title=f"{source.title} Copy",
                entry_state_json=dict(source.entry_state_json),
                trigger=source.trigger,
                required_events_json=list(source.required_events_json),
                emotional_change_json=dict(source.emotional_change_json),
                exit_state_json=dict(source.exit_state_json),
                next_story_pressure=source.next_story_pressure,
                min_clip_budget=source.min_clip_budget,
                target_clip_budget=source.target_clip_budget,
                max_clip_budget=source.max_clip_budget,
                exit_condition=source.exit_condition,
            )
            session.add(clone)
            session.flush()
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="BEAT_DUPLICATED",
                affected=[source.id, clone.id],
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/scenes/{scene_id}/beats/reorder", response_model=StoryStructureResponse)
def reorder_beats(
    scene_id: uuid.UUID, payload: ReorderRequest, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            scene = cast(Scene, get_node(session, "SCENE", scene_id))
            episode = scene.act.episode
            assert_expected_revision(session, episode.id, payload.expected_revision)
            active = [item for item in scene.beats if item.archived_at is None]
            if set(payload.ordered_ids) != {item.id for item in active}:
                raise StoryAuthoringError("ordered_ids must contain every active Beat exactly once")
            before = structure_snapshot(session, episode)
            by_id = {item.id: item for item in active}
            renumber([by_id[item] for item in payload.ordered_ids])
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type="BEATS_REORDERED",
                affected=list(payload.ordered_ids),
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.get("/structure/{kind}/{node_id}/delete-impact")
def get_delete_impact(kind: NodeKind, node_id: uuid.UUID, request: Request) -> dict[str, Any]:
    with _factory(request)() as session:
        try:
            return deletion_impact(session, kind, node_id)
        except StoryAuthoringError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/structure/{kind}/{node_id}/delete", response_model=StoryStructureResponse)
def confirm_delete(
    kind: NodeKind, node_id: uuid.UUID, payload: DeleteRequest, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            node = get_node(session, kind, node_id)
            episode = node_episode(node)
            assert_expected_revision(session, episode.id, payload.expected_revision)
            impact = deletion_impact(session, kind, node_id)
            if impact["impact_fingerprint"] != payload.impact_fingerprint:
                raise StoryRevisionConflict("delete impact changed; review it again")
            before = structure_snapshot(session, episode)
            affected = delete_node(session, node, impact)
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type=f"{kind}_DELETED",
                affected=affected,
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.post("/structure/{kind}/{node_id}/archive", response_model=StoryStructureResponse)
def confirm_archive(
    kind: NodeKind, node_id: uuid.UUID, payload: DeleteRequest, request: Request
) -> StoryStructureResponse:
    with _factory(request)() as session:
        try:
            node = get_node(session, kind, node_id)
            episode = node_episode(node)
            assert_expected_revision(session, episode.id, payload.expected_revision)
            impact = deletion_impact(session, kind, node_id)
            if impact["impact_fingerprint"] != payload.impact_fingerprint:
                raise StoryRevisionConflict("archive impact changed; review it again")
            before = structure_snapshot(session, episode)
            actor, _source = _actor(request)
            affected = archive_node(node, actor)
            return _finish(
                session,
                episode,
                meta=payload,
                request=request,
                change_type=f"{kind}_ARCHIVED",
                affected=affected,
                before=before,
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc


@router.get("/episodes/{episode_id}/structure-revisions")
def list_structure_revisions(episode_id: uuid.UUID, request: Request) -> list[dict[str, Any]]:
    with _factory(request)() as session:
        _episode(session, episode_id)
        items = session.scalars(
            select(StoryStructureRevision)
            .where(StoryStructureRevision.episode_id == episode_id)
            .order_by(StoryStructureRevision.revision_number.desc())
        ).all()
        return [
            {
                "id": item.id,
                "revision_number": item.revision_number,
                "actor": item.actor,
                "source": item.source,
                "change_type": item.change_type,
                "affected_ids": item.affected_ids_json,
                "created_at": item.created_at,
            }
            for item in items
        ]


@router.get("/episodes/{episode_id}/bible/draft", response_model=BibleDraftResponse)
def get_bible_draft(episode_id: uuid.UUID, request: Request) -> BibleDraftResponse:
    with _factory(request)() as session:
        episode = _episode(session, episode_id)
        draft = _draft(episode)
        return BibleDraftResponse(
            episode_id=episode.id,
            revision=current_revision(session, episode.id),
            bible=draft,
            validation=_validation(draft),
        )


@router.put("/episodes/{episode_id}/bible/draft", response_model=BibleDraftResponse)
def save_bible_draft(
    episode_id: uuid.UUID, payload: BibleDraftUpdate, request: Request
) -> BibleDraftResponse:
    with _factory(request)() as session:
        episode = _episode(session, episode_id)
        try:
            if not _existing(session, episode.id, payload.idempotency_key):
                assert_expected_revision(session, episode.id, payload.expected_revision)
                before = structure_snapshot(session, episode)
                episode.bible_json = payload.bible.model_dump(mode="json", exclude_none=True)
                episode.title = payload.bible.title or episode.title
                episode.target_runtime_sec = payload.bible.target_runtime_sec
                actor, source = _actor(request)
                record_revision(
                    session,
                    episode,
                    change_type="BIBLE_DRAFT_UPDATED",
                    actor=actor,
                    source=source,
                    idempotency_key=payload.idempotency_key,
                    affected_ids=[episode.id],
                    before=before,
                )
                session.commit()
            draft = _draft(episode)
            return BibleDraftResponse(
                episode_id=episode.id,
                revision=current_revision(session, episode.id),
                bible=draft,
                validation=_validation(draft),
            )
        except StoryAuthoringError as exc:
            raise _translate(exc) from exc
