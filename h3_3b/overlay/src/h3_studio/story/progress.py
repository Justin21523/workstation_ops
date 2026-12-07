"""Deterministic story hierarchy progress derived from approved evidence."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from h3_studio.db.models import Act, Beat, Episode, Scene
from h3_studio.story.authority_service import StoryExecutionAuthority
from h3_studio.story.pacing_authority import (
    beat_completion_allowed,
)
from h3_studio.story.structured_events import normalize_beat_events


@dataclass(frozen=True, slots=True)
class StoryProgress:
    status: str
    act_id: str | None
    scene_id: str | None
    beat_id: str | None
    accepted_clip_count: int
    remaining_clip_budget: int | None
    codes: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.act_id is not None and self.scene_id is not None and self.beat_id is not None


@dataclass(frozen=True, slots=True)
class StoryPosition:
    """Authoritative position for the next generated Clip.

    This object is deliberately derived from approved production evidence.  A
    planner proposal never participates in choosing the position.
    """

    clip_index: int
    act_id: str
    scene_id: str
    beat_id: str
    beat_clip_number: int
    accepted_clip_count: int
    required_events_satisfied: tuple[str, ...]
    required_events_remaining: tuple[str, ...]
    exit_condition_met: bool
    status: str
    required_event_ids: tuple[str, ...] = ()
    required_event_ids_satisfied: tuple[str, ...] = ()
    required_event_ids_remaining: tuple[str, ...] = ()
    allowed_event_ids_this_clip: tuple[str, ...] = ()
    reserved_event_ids_for_future_clips: tuple[str, ...] = ()
    schedule_version: str = ""
    current_scheduled_unit: dict[str, Any] | None = None
    remaining_scheduled_units: tuple[dict[str, Any], ...] = ()


def _event_key(value: object) -> str:
    return " ".join(str(value).casefold().split())


def _required_event_values(beat: Beat) -> list[object]:
    """Read structured BeatEvent authority, with legacy JSON compatibility."""
    structured = [
        event.title
        for event in getattr(beat, "events", ())
        if getattr(event, "is_active", True)
    ]
    return structured or list(beat.required_events_json or [])


def _required_event_records(beat: Beat) -> tuple[dict[str, Any], ...]:
    return normalize_beat_events(_required_event_values(beat))


def _observed_event_ids(
    values: list[object] | tuple[object, ...],
    records: tuple[dict[str, Any], ...],
) -> set[str]:
    by_id = {str(item["event_id"]): str(item["event_id"]) for item in records}
    by_title = {
        _event_key(item["title"]): str(item["event_id"])
        for item in records
    }
    result: set[str] = set()
    for value in values:
        if isinstance(value, dict):
            event_id = value.get("event_id") or value.get("event_key") or value.get("id")
            title = value.get("title") or value.get("description")
        else:
            event_id = value
            title = value
        if event_id is not None and str(event_id) in by_id:
            result.add(by_id[str(event_id)])
        elif title is not None and _event_key(title) in by_title:
            result.add(by_title[_event_key(title)])
    return result


def _approved_clips(episode: Episode) -> list[Any]:
    return sorted(
        [clip for clip in episode.clips if clip.status.value == "ACCEPTED"],
        key=lambda clip: clip.clip_index,
    )


def resolve_story_progress(
    episode: Episode, *, runtime_first_enabled: bool
) -> StoryProgress:
    """Resolve the next story node without allowing LLM-driven jumps.

    LF2-R4T-F14-Q3: ``runtime_first_enabled`` is required, never defaulted --
    every caller must resolve it from a real settings object via
    ``core.config.resolve_runtime_first_enabled`` first. A silent
    ``= True`` default here was the root cause of the F14-C2 rollback-
    coverage gap (several callers omitted the argument and got runtime-first
    behavior regardless of the central rollback flag).
    """
    accepted = _approved_clips(episode)
    if not episode.acts:
        return StoryProgress("STORY_PLAN_REQUIRED", None, None, None, len(accepted), None)

    current = next((clip for clip in reversed(accepted) if clip.beat_id), None)
    beat: Beat | None = current.beat if current else _first_beat(episode.acts)
    if beat is None:
        return StoryProgress("STORY_PLAN_REQUIRED", None, None, None, len(accepted), None)
    scene: Scene = beat.scene
    act: Act = scene.act
    beat_clips = [clip for clip in accepted if clip.beat_id == beat.id]
    count = len(beat_clips)
    if current is None:
        return StoryProgress(
            "STAY_ON_CURRENT_BEAT",
            str(act.id),
            str(scene.id),
            str(beat.id),
            0,
            max(beat.max_clip_budget, 0),
        )
    execution = StoryExecutionAuthority.beat_plan(
        beat, accepted, episode=episode, runtime_first_enabled=runtime_first_enabled
    )
    if not beat_completion_allowed(execution):
        # LF2-R4T-F14-C2: static min/target/max_clip_budget no longer
        # decide LIVE Beat progression -- `execution.status` (runtime-first
        # authority when enabled, legacy static plan otherwise) is the
        # single source of truth. `execution.status == "REPLAN_REQUIRED"`
        # is the only case that used to hard-stop on `count >= max_clip_budget`;
        # runtime-first authority instead legitimately continues/extends
        # whenever Episode runtime remains feasible (see
        # shadow_runtime_authority.py's EXTENSION_NEEDED path), reported
        # here as ordinary STAY_ON_CURRENT_BEAT, not a budget failure.
        if execution.status == "REPLAN_REQUIRED":
            return StoryProgress(
                "STAY_ON_CURRENT_BEAT",
                str(act.id),
                str(scene.id),
                str(beat.id),
                count,
                0,
                execution.codes or ("BEAT_OVER_MAX_BUDGET",),
                ("Beat cannot advance: runtime-first authority reports Episode-runtime infeasibility or the legacy budget/evidence remains unresolved.",),
            )
        # Legacy-compatible diagnostic labeling only -- evidence, not authority.
        code = (
            "BEAT_UNDER_MIN_BUDGET"
            if count < beat.min_clip_budget
            else "BEAT_OVER_TARGET"
            if count > beat.target_clip_budget
            else None
        )
        return StoryProgress(
            "STAY_ON_CURRENT_BEAT",
            str(act.id),
            str(scene.id),
            str(beat.id),
            count,
            max(beat.max_clip_budget - count, 0),
            (code,) if code else execution.codes,
            (
                "Beat is below its minimum clip budget; the exit condition cannot be accepted."
                if code == "BEAT_UNDER_MIN_BUDGET"
                else "Beat is above its target clip budget; confirm the exit condition."
            ,) if code else (),
        )
    next_beat = _next_active(beat.scene.beats, beat)
    if next_beat:
        return _progress_for(next_beat, episode, "ADVANCE_TO_NEXT_BEAT")
    next_scene = _next_active(act.scenes, scene)
    if next_scene and next_scene.beats:
        return _progress_for(next_scene.beats[0], episode, "ADVANCE_TO_NEXT_SCENE")
    next_act = _next_active(episode.acts, act)
    if next_act and next_act.scenes and next_act.scenes[0].beats:
        return _progress_for(next_act.scenes[0].beats[0], episode, "ADVANCE_TO_NEXT_ACT")
    return StoryProgress("EPISODE_COMPLETE", str(act.id), str(scene.id), str(beat.id), count, 0)


def record_approved_clip_progress(
    episode: Episode,
    clip: Any,
    *,
    confirmed_events: tuple[str, ...] | list[str] | None = None,
    exit_condition_met: bool | None = None,
) -> None:
    """Persist deterministic Beat progress after canonical approval.

    This records evidence only; it never promotes a Beat based on an LLM
    suggestion.  The explicit ending evidence is the only completion signal.
    """
    beat = clip.beat
    if beat is None:
        return
    current = dict(beat.progress_json or {})
    approved_clips = [
        item for item in episode.clips
        if item.status.value == "ACCEPTED" and item.beat_id == beat.id
    ]
    if clip not in approved_clips:
        approved_clips.append(clip)

    records = _required_event_records(beat)
    completed_ids: set[str] = set()
    for item in approved_clips:
        # The current Clip's ending is still a planned/observed payload at
        # this call site.  Only the explicit review receipt may promote its
        # events; otherwise a planned ``completed_events`` field would become
        # canonical merely because the operator approved the Candidate.
        if item is clip and (confirmed_events is not None or exit_condition_met is not None):
            continue
        if isinstance(item.actual_ending_state_json, dict):
            completed_ids.update(
                _observed_event_ids(
                    list(item.actual_ending_state_json.get("completed_events", [])),
                    records,
                )
            )
    if confirmed_events:
        completed_ids.update(_observed_event_ids(list(confirmed_events), records))

    required_ids = {str(item["event_id"]) for item in records}
    satisfied = completed_ids & required_ids
    remaining = required_ids - satisfied

    # LF2-R4T-F12: completing every required_event is necessary but not
    # sufficient to exit a Beat. The number of Clips a Beat actually uses
    # (within [min, target, max]) is a creative pacing decision, not a
    # checklist -- only an explicit, human-confirmed exit_condition_met may
    # promote a Beat. Required-events completion alone used to silently
    # short-circuit this (bool(exit_condition_met) or all_required_met),
    # which ended Beats the moment their event checklist was ticked off
    # regardless of what the reviewer actually confirmed about the beat's
    # narrative exit_condition -- contradicting this function's own
    # documented contract that only the explicit review receipt may promote
    # a Beat (see the confirmed_events/exit_condition_met guard above).
    exit_met = bool(len(approved_clips) >= beat.min_clip_budget and bool(exit_condition_met))

    current.update(
        {
            "schema_version": 2,
            "accepted_clip_count": len(approved_clips),
            "accepted_clip_ids": [str(item.id) for item in approved_clips],
            "last_accepted_clip_index": clip.clip_index,
            "completed_event_ids": sorted(completed_ids),
            "completed_event_titles": [
                str(item["title"])
                for item in records
                if str(item["event_id"]) in completed_ids
            ],
            "completed_events": [
                _event_key(item["title"])
                for item in records
                if str(item["event_id"]) in completed_ids
            ],
            "required_events_satisfied": sorted(
                (_event_key(item["title"]) for item in records if str(item["event_id"]) in satisfied),
                key=_event_key,
            ),
            "required_events_remaining": sorted(
                (_event_key(item["title"]) for item in records if str(item["event_id"]) in remaining),
                key=_event_key,
            ),
            "required_event_ids_satisfied": sorted(satisfied),
            "required_event_ids_remaining": sorted(remaining),
            "current_actual_state": dict(clip.actual_ending_state_json or {}),
            "exit_condition_met": exit_met,
            "status": "COMPLETED" if exit_met else "ACTIVE",
            "min_clip_budget": beat.min_clip_budget,
            "target_clip_budget": beat.target_clip_budget,
            "max_clip_budget": beat.max_clip_budget,
        }
    )
    beat.progress_json = current

    # Keep compatibility in clip.actual_ending_state_json
    if isinstance(clip.actual_ending_state_json, dict):
        ending_dict = dict(clip.actual_ending_state_json)
        ending_dict["completed_events"] = [
            _event_key(item["title"])
            for item in records
            if str(item["event_id"]) in completed_ids
        ]
        ending_dict["completed_event_titles"] = [
            str(item["title"])
            for item in records
            if str(item["event_id"]) in completed_ids
        ]
        ending_dict["completed_event_ids"] = sorted(completed_ids)
        ending_dict["exit_condition_met"] = exit_met
        clip.actual_ending_state_json = ending_dict


def resolve_story_position_for_next_clip(
    episode: Episode,
    *,
    session: Any | None = None,
    runtime_first_enabled: bool,
) -> StoryPosition:
    """Resolve the next Clip's persisted story hierarchy before planning.

    LF2-R4T-F14-Q3: ``runtime_first_enabled`` is required -- see
    ``resolve_story_progress``'s docstring for why.
    """
    accepted = _approved_clips(episode)
    progress = resolve_story_progress(episode, runtime_first_enabled=runtime_first_enabled)
    if not progress.resolved:
        raise ValueError("STORY_POSITION_UNRESOLVED")

    beat = next(
        (
            beat
            for act in episode.acts
            for scene in act.scenes
            for beat in scene.beats
            if str(beat.id) == progress.beat_id
        ),
        None,
    )
    if beat is None:
        raise ValueError("STORY_POSITION_UNRESOLVED")
    beat_clips = [clip for clip in accepted if clip.beat_id == beat.id]
    execution = StoryExecutionAuthority.beat_plan(
        beat, accepted, session=session, episode=episode, runtime_first_enabled=runtime_first_enabled
    )
    satisfied = {
        _event_key(item) for item in execution.required_events_satisfied
    }
    # LF2-R4T-F14-C2: replaces the old `len(beat_clips) >= beat.max_clip_budget`
    # hard stop -- REPLAN_REQUIRED now comes only from execution.status
    # (runtime-first Episode-infeasibility, or the legacy path's own
    # equivalent condition when runtime-first is disabled), never from a
    # bare Clip-count comparison.
    if execution.status == "REPLAN_REQUIRED" and not beat_completion_allowed(execution):
        raise ValueError("BEAT_REPLAN_REQUIRED")
    return StoryPosition(
        clip_index=(max((clip.clip_index for clip in accepted), default=0) + 1),
        act_id=str(beat.scene.act.id),
        scene_id=str(beat.scene.id),
        beat_id=str(beat.id),
        beat_clip_number=len(beat_clips) + 1,
        accepted_clip_count=len(beat_clips),
        required_events_satisfied=tuple(sorted(satisfied)),
        required_events_remaining=tuple(
            sorted(_event_key(item) for item in execution.required_events_remaining)
        ),
        exit_condition_met=beat_completion_allowed(execution),
        status=progress.status,
        required_event_ids=execution.required_event_ids,
        required_event_ids_satisfied=execution.required_event_ids_satisfied,
        required_event_ids_remaining=execution.required_event_ids_remaining,
        allowed_event_ids_this_clip=execution.allowed_event_ids_this_clip,
        reserved_event_ids_for_future_clips=execution.reserved_event_ids_for_future_clips,
        schedule_version=execution.schedule_version,
        current_scheduled_unit=execution.current_scheduled_unit,
        remaining_scheduled_units=execution.remaining_scheduled_units,
    )


def _first_beat(acts: list[Act]) -> Beat | None:
    for act in acts:
        for scene in act.scenes:
            for beat in scene.beats:
                if beat.archived_at is None:
                    return beat
    return None


def _next_active(items: list[Any], current: Any) -> Any | None:
    active = [item for item in items if item.archived_at is None]
    try:
        return active[active.index(current) + 1]
    except (ValueError, IndexError):
        return None


def _progress_for(beat: Beat, episode: Episode, status: str) -> StoryProgress:
    count = sum(
        1 for clip in episode.clips if clip.status.value == "ACCEPTED" and clip.beat_id == beat.id
    )
    return StoryProgress(
        status,
        str(beat.scene.act.id),
        str(beat.scene.id),
        str(beat.id),
        count,
        max(beat.max_clip_budget - count, 0),
    )
