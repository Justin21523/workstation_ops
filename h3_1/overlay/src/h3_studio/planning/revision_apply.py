from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from h3_studio.db.models import Act, Beat, PlanningRevision, Scene
from h3_studio.domain.enums import PlanningRevisionType
from h3_studio.story.schemas import EpisodeBible, EpisodeBibleDraft
from h3_studio.story.speech_authority import SpeechRequirement, set_beat_speech_requirement
from h3_studio.story.temporal import validate_scene_transition_payload


class RevisionApplyError(ValueError):
    """Raised when a confirmed hierarchy revision cannot be applied safely."""


class ActProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence_number: int = Field(ge=1)
    title: str = Field(min_length=1)
    purpose: str | None = None
    dramatic_function: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    exit_state: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


class ActPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    acts: tuple[ActProposal, ...] = Field(min_length=1)


class SceneProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence_number: int = Field(ge=1)
    title: str = Field(min_length=1)
    location: str | None = None
    purpose: str | None = None
    goal: str | None = None
    conflict: str | None = None
    participants: list[str] = Field(default_factory=list)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    required_exit_state: dict[str, Any] = Field(default_factory=dict)
    camera_profile: str | None = None
    dialogue_density: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    estimated_clip_budget: int | None = Field(default=None, ge=0)
    entry_transition: str | None = None
    exit_transition: str | None = None
    transition: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_transition(cls, data: Any) -> Any:
        if isinstance(data, dict) and "transition" not in data and "transition_json" in data:
            data = dict(data)
            data["transition"] = data.pop("transition_json")
        return data

    @field_validator("transition", mode="before")
    @classmethod
    def _validate_transition(cls, value: Any) -> dict[str, Any]:
        return validate_scene_transition_payload(value)


class ScenePlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    act_id: str
    scenes: tuple[SceneProposal, ...] = Field(min_length=1)


class BeatProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence_number: int = Field(ge=1)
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


class BeatPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    scene_id: str
    beats: tuple[BeatProposal, ...] = Field(min_length=1)


class FullBeatProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    sequence_number: int = Field(ge=1)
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


class FullSceneProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    sequence_number: int = Field(ge=1)
    title: str = Field(min_length=1)
    location: str | None = None
    purpose: str | None = None
    goal: str | None = None
    conflict: str | None = None
    participants: list[str] = Field(default_factory=list)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    required_exit_state: dict[str, Any] = Field(default_factory=dict)
    camera_profile: str | None = None
    dialogue_density: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    estimated_clip_budget: int | None = Field(default=None, ge=0)
    entry_transition: str | None = None
    exit_transition: str | None = None
    transition: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    beats: tuple[FullBeatProposal, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def _normalize_transition(cls, data: Any) -> Any:
        if isinstance(data, dict) and "transition" not in data and "transition_json" in data:
            data = dict(data)
            data["transition"] = data.pop("transition_json")
        return data

    @field_validator("transition", mode="before")
    @classmethod
    def _validate_transition(cls, value: Any) -> dict[str, Any]:
        return validate_scene_transition_payload(value)


class FullActProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    sequence_number: int = Field(ge=1)
    title: str = Field(min_length=1)
    purpose: str | None = None
    dramatic_function: str | None = None
    target_runtime_sec: int | None = Field(default=None, gt=0)
    entry_state: dict[str, Any] = Field(default_factory=dict)
    exit_state: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None
    scenes: tuple[FullSceneProposal, ...] = ()


class FullStoryPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    acts: tuple[FullActProposal, ...] = Field(min_length=1)


def apply_confirmed_revision(session: Session, revision: PlanningRevision) -> None:
    try:
        if revision.revision_type is PlanningRevisionType.EPISODE_BIBLE:
            draft = EpisodeBibleDraft.model_validate(revision.payload_json)
            # Drafts may retain provider metadata, but the confirmed Bible
            # is a strict production document.  Copy only schema-owned keys.
            draft_data = draft.model_dump()
            bible_data = {
                key: draft_data[key] for key in EpisodeBible.model_fields if key in draft_data
            }
            bible = EpisodeBible.model_validate(bible_data)
            revision.episode.bible_json = bible.model_dump(mode="json")
        elif revision.revision_type is PlanningRevisionType.ACT_PLAN:
            _apply_acts(session, revision)
        elif revision.revision_type is PlanningRevisionType.SCENE_PLAN:
            _apply_scenes(session, revision)
        elif revision.revision_type is PlanningRevisionType.BEAT_PLAN:
            _apply_beats(session, revision)
        elif revision.revision_type.value == "FULL_STORY_PLAN":
            _apply_full_story(session, revision)
    except (ValidationError, ValueError, TypeError) as exc:
        raise RevisionApplyError("planning revision payload is invalid") from exc


def _apply_acts(session: Session, revision: PlanningRevision) -> None:
    payload = ActPlanPayload.model_validate(revision.payload_json)
    numbers = [item.sequence_number for item in payload.acts]
    if len(numbers) != len(set(numbers)):
        raise RevisionApplyError("act sequence numbers must be unique")
    existing = {act.sequence_number: act for act in revision.episode.acts}
    for item in payload.acts:
        act = existing.get(item.sequence_number)
        if act is None:
            act = Act(
                episode=revision.episode,
                sequence_number=item.sequence_number,
                title=item.title,
            )
            session.add(act)
        act.title = item.title
        act.purpose = item.purpose
        act.dramatic_function = item.dramatic_function
        act.target_runtime_sec = item.target_runtime_sec
        act.entry_state_json = item.entry_state
        act.exit_state_json = item.exit_state
        act.notes = item.notes


def _apply_scenes(session: Session, revision: PlanningRevision) -> None:
    payload = ScenePlanPayload.model_validate(revision.payload_json)
    act = session.get(Act, payload.act_id)
    if act is None or act.episode_id != revision.episode_id:
        raise RevisionApplyError("scene plan parent act does not belong to episode")
    numbers = [item.sequence_number for item in payload.scenes]
    if len(numbers) != len(set(numbers)):
        raise RevisionApplyError("scene sequence numbers must be unique")
    existing = {scene.sequence_number: scene for scene in act.scenes}
    for item in payload.scenes:
        scene = existing.get(item.sequence_number)
        if scene is None:
            scene = Scene(
                act=act,
                sequence_number=item.sequence_number,
                title=item.title,
                transition_json=item.transition,
            )
            session.add(scene)
        scene.title = item.title
        scene.location = item.location
        scene.purpose = item.purpose
        scene.goal = item.goal
        scene.conflict = item.conflict
        scene.participants_json = item.participants
        scene.entry_state_json = item.entry_state
        scene.required_exit_state_json = item.required_exit_state
        scene.camera_profile = item.camera_profile
        scene.dialogue_density = item.dialogue_density
        scene.target_runtime_sec = item.target_runtime_sec
        scene.estimated_clip_budget = item.estimated_clip_budget
        scene.entry_transition = item.entry_transition
        scene.exit_transition = item.exit_transition
        scene.transition_json = item.transition
        scene.notes = item.notes


def _apply_beats(session: Session, revision: PlanningRevision) -> None:
    payload = BeatPlanPayload.model_validate(revision.payload_json)
    scene = session.get(Scene, payload.scene_id)
    if scene is None or scene.act.episode_id != revision.episode_id:
        raise RevisionApplyError("beat plan parent scene does not belong to episode")
    numbers = [item.sequence_number for item in payload.beats]
    if len(numbers) != len(set(numbers)):
        raise RevisionApplyError("beat sequence numbers must be unique")
    for item in payload.beats:
        if not (item.min_clip_budget <= item.target_clip_budget <= item.max_clip_budget):
            raise RevisionApplyError("beat clip budgets must be ordered")
    existing = {beat.sequence_number: beat for beat in scene.beats}
    for item in payload.beats:
        beat = existing.get(item.sequence_number)
        if beat is None:
            beat = Beat(scene=scene, sequence_number=item.sequence_number, title=item.title)
            session.add(beat)
        beat.title = item.title
        beat.entry_state_json = set_beat_speech_requirement(
            item.entry_state, item.speech_requirement
        )
        beat.trigger = item.trigger
        beat.required_events_json = item.required_events
        beat.emotional_change_json = item.emotional_change
        beat.exit_state_json = item.exit_state
        beat.next_story_pressure = item.next_story_pressure
        beat.min_clip_budget = item.min_clip_budget
        beat.target_clip_budget = item.target_clip_budget
        beat.max_clip_budget = item.max_clip_budget
        beat.exit_condition = item.exit_condition
        beat.objective = item.objective
        beat.character_change = item.character_change
        beat.dialogue_intent = item.dialogue_intent
        beat.visual_intent = item.visual_intent
        beat.notes = item.notes


def _apply_full_story(session: Session, revision: PlanningRevision) -> None:
    from datetime import datetime

    payload = FullStoryPlanPayload.model_validate(revision.payload_json)

    # 進行非破壞性存檔與 superseding
    now = datetime.now()
    for act in revision.episode.acts:
        if not act.archived_at:
            act.archived_at = now
            act.archived_by = "FULL_STORY_REVISION"
        for scene in act.scenes:
            if not scene.archived_at:
                scene.archived_at = now
                scene.archived_by = "FULL_STORY_REVISION"
            for beat in scene.beats:
                if not beat.archived_at:
                    beat.archived_at = now
                    beat.archived_by = "FULL_STORY_REVISION"

    # 建立全新階層大綱
    for act_prop in payload.acts:
        act = Act(
            episode=revision.episode,
            sequence_number=act_prop.sequence_number,
            title=act_prop.title,
            purpose=act_prop.purpose,
            dramatic_function=act_prop.dramatic_function,
            target_runtime_sec=act_prop.target_runtime_sec,
            entry_state_json=act_prop.entry_state,
            exit_state_json=act_prop.exit_state,
            notes=act_prop.notes,
        )
        session.add(act)
        session.flush()

        for scene_prop in act_prop.scenes:
            scene = Scene(
                act=act,
                sequence_number=scene_prop.sequence_number,
                title=scene_prop.title,
                location=scene_prop.location,
                purpose=scene_prop.purpose,
                goal=scene_prop.goal,
                conflict=scene_prop.conflict,
                participants_json=scene_prop.participants,
                entry_state_json=scene_prop.entry_state,
                required_exit_state_json=scene_prop.required_exit_state,
                camera_profile=scene_prop.camera_profile,
                dialogue_density=scene_prop.dialogue_density,
                target_runtime_sec=scene_prop.target_runtime_sec,
                estimated_clip_budget=scene_prop.estimated_clip_budget,
                entry_transition=scene_prop.entry_transition,
                exit_transition=scene_prop.exit_transition,
                transition_json=scene_prop.transition,
                notes=scene_prop.notes,
            )
            session.add(scene)
            session.flush()

            for beat_prop in scene_prop.beats:
                beat = Beat(
                    scene=scene,
                    sequence_number=beat_prop.sequence_number,
                    title=beat_prop.title,
                    entry_state_json=set_beat_speech_requirement(
                        beat_prop.entry_state, beat_prop.speech_requirement
                    ),
                    trigger=beat_prop.trigger,
                    required_events_json=beat_prop.required_events,
                    emotional_change_json=beat_prop.emotional_change,
                    exit_state_json=beat_prop.exit_state,
                    next_story_pressure=beat_prop.next_story_pressure,
                    min_clip_budget=beat_prop.min_clip_budget,
                    target_clip_budget=beat_prop.target_clip_budget,
                    max_clip_budget=beat_prop.max_clip_budget,
                    exit_condition=beat_prop.exit_condition,
                    objective=beat_prop.objective,
                    character_change=beat_prop.character_change,
                    dialogue_intent=beat_prop.dialogue_intent,
                    visual_intent=beat_prop.visual_intent,
                    notes=beat_prop.notes,
                )
                session.add(beat)
