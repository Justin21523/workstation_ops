"""Backend turn expansion: one multi-voice ClipSpec becomes a run of PLANNED Clips with stored per-turn specs."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, ClipTurnPlan, EpisodePromptSetting, PromptCharacter
from h3_studio.domain.enums import ClipStatus, SceneTransitionMode
from h3_studio.planning.h3_prompt_v3.apply import uses_v31
from h3_studio.planning.h3_prompt_v3.compiler import FPS, V31Error
from h3_studio.planning.h3_prompt_v3.turns import expand_spec, resolve_switch


def turn_plan(session: Session, clip_id: uuid.UUID) -> ClipTurnPlan | None:
    return session.get(ClipTurnPlan, clip_id)


def switch_mode(session: Session, episode_id: uuid.UUID) -> str:
    setting = session.get(EpisodePromptSetting, episode_id)
    return str(((setting.options_json if setting else None) or {}).get("switch_mode") or "auto")


def same_speaker_context_mode(session: Session, episode_id: uuid.UUID) -> str:
    setting = session.get(EpisodePromptSetting, episode_id)
    return str(((setting.options_json if setting else None) or {}).get("same_speaker_context_mode") or "short")


def join_plan(session: Session, plan: ClipTurnPlan | None) -> tuple[str | None, int | None]:
    """(role, video context) of a stored segment under the Episode's current switch option.

    Speaker changes use switch_mode; same-speaker continuations use same_speaker_context_mode (5/5 when 'short').
    A video context of None means the workflow default."""
    if plan is None or plan.segment_index <= 1:
        return None, None
    if plan.workflow_role == "START":
        return "START", None
    previous = session.scalar(select(ClipTurnPlan).where(ClipTurnPlan.group_id == plan.group_id,
                                                         ClipTurnPlan.segment_index == plan.segment_index - 1))
    if plan.reason != "turn_split" or previous is None or previous.speaker_key == plan.speaker_key:
        if same_speaker_context_mode(session, plan.episode_id) == "short":
            return "SPEAKER_FIX", 5
        return plan.workflow_role, None
    mode = switch_mode(session, plan.episode_id)
    words = sum(len(t["text"].split()) for t in plan.spec_json.get("dialogue_turns") or [])
    choice = resolve_switch(mode, words)
    if choice == "start":
        return "START", None
    return "SPEAKER_FIX", 5 if choice == "short" else None


def resolve_same_scene_continuity(
    session: Session,
    clip: Clip,
    spec: dict,
    story_packet: Any,
    segment_role: str | None,
    segment_context: int | None,
) -> tuple[str | None, int | None, Any]:
    """In v3 same-scene continuity, keep 5/5 SPEAKER_FIX on entrances, speaker changes, or short same-speaker turns."""
    if clip.clip_index <= 1 or not uses_v31(session, clip.id):
        return segment_role, segment_context, story_packet
    if story_packet.scene_transition_authority is SceneTransitionMode.NEW_SCENE_REESTABLISH:
        return segment_role, segment_context, story_packet
    if segment_role == "START":
        return segment_role, segment_context, story_packet
    if segment_role == "SPEAKER_FIX" and segment_context == 5:
        return segment_role, segment_context, story_packet

    previous = session.scalar(select(Clip).where(Clip.episode_id == clip.episode_id, Clip.clip_index == clip.clip_index - 1))
    prev_cand = session.get(Candidate, previous.canonical_candidate_id) if previous and previous.canonical_candidate_id else None
    prev_spec = (prev_cand.clip_spec_json or {}) if prev_cand else {}
    prev_present = set(prev_spec.get("present_subject_keys") or [])
    cur_present = set(spec.get("present_subject_keys") or [])
    cast_grew = bool(prev_present and (cur_present - prev_present))

    turns = sorted(spec.get("dialogue_turns") or [], key=lambda t: t.get("order", 0))
    first_spk = turns[0].get("speaker_key") if turns else None
    prev_last = (previous.actual_last_speaker or prev_spec.get("last_speaker")) if previous else None
    speaker_changed = bool(first_spk and prev_last and first_spk != prev_last)
    short_same_speaker = bool(turns) and same_speaker_context_mode(session, clip.episode_id) == "short"

    if cast_grew or speaker_changed or short_same_speaker:
        return "SPEAKER_FIX", 5, story_packet
    return segment_role, segment_context, story_packet


def expand_clip(session: Session, clip: Clip, spec: dict) -> list[ClipTurnPlan]:
    """Create the segment Clips after ``clip``. Returns [] when the switch is off or one Clip is enough."""
    if not uses_v31(session, clip.id):
        return []
    existing = turn_plan(session, clip.id)
    if existing is not None:
        return list(session.scalars(select(ClipTurnPlan).where(ClipTurnPlan.group_id == existing.group_id)
                                    .order_by(ClipTurnPlan.segment_index)))
    characters = [{"speaker_key": c.speaker_key, "name": c.display_name} for c in session.scalars(
        select(PromptCharacter).where(PromptCharacter.project_id == clip.episode.project_id))]
    segments = expand_spec(spec, characters, switch_mode(session, clip.episode_id))
    if len(segments) < 2:
        return []
    last_index = session.scalar(select(func.max(Clip.clip_index)).where(Clip.episode_id == clip.episode_id))
    if clip.clip_index != last_index:
        raise V31Error("EXPANSION_NEEDS_LAST_CLIP", "turn expansion appends Clips, so the Clip must be the Episode's last one")
    if session.scalar(select(func.count(Candidate.id)).where(Candidate.clip_id == clip.id)):
        raise V31Error("EXPANSION_AFTER_RENDER", "the Clip already has a Candidate")
    group = uuid.uuid4()
    clips = [clip]
    for offset in range(1, len(segments)):
        item = Clip(episode_id=clip.episode_id, clip_index=clip.clip_index + offset, act_id=clip.act_id,
                    scene_id=clip.scene_id, beat_id=clip.beat_id, status=ClipStatus.PLANNED, purpose=clip.purpose)
        session.add(item)
        clips.append(item)
    session.flush()
    plans = []
    for index, (target, segment) in enumerate(zip(clips, segments), 1):
        plan = ClipTurnPlan(clip_id=target.id, episode_id=clip.episode_id, group_id=group, segment_index=index,
                            segment_count=len(segments), workflow_role=segment["role"], speaker_key=segment["speaker_key"],
                            spec_json=segment["spec"], estimated_frames=segment["estimated_frames"], reason=segment["reason"])
        session.add(plan)
        plans.append(plan)
    session.flush()
    return plans


def planned_runtime(session: Session, episode_id: uuid.UUID) -> dict:
    """Runtime estimate of expanded Clips from their real frame counts (context frames are trimmed from the output)."""
    rows = list(session.scalars(select(ClipTurnPlan).where(ClipTurnPlan.episode_id == episode_id)))
    seconds = {r.clip_id: (r.estimated_frames - ((join_plan(session, r)[1] or 22) if r.workflow_role in ("CONTINUE", "SPEAKER_FIX") else 0)) / FPS
               for r in rows}
    accepted = set(session.scalars(select(Clip.id).where(Clip.episode_id == episode_id, Clip.status == ClipStatus.ACCEPTED)))
    return {"turn_clips": len(rows), "estimated_seconds": round(sum(seconds.values()), 3),
            "pending_seconds": round(sum(v for k, v in seconds.items() if k not in accepted), 3)}
