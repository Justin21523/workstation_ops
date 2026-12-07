"""Backend turn expansion: one multi-voice ClipSpec becomes a run of PLANNED Clips with stored per-turn specs."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, ClipTurnPlan, EpisodePromptSetting, PromptCharacter
from h3_studio.domain.enums import ClipStatus
from h3_studio.planning.h3_prompt_v3.apply import uses_v31
from h3_studio.planning.h3_prompt_v3.compiler import FPS, V31Error
from h3_studio.planning.h3_prompt_v3.turns import expand_spec, resolve_switch


def turn_plan(session: Session, clip_id: uuid.UUID) -> ClipTurnPlan | None:
    return session.get(ClipTurnPlan, clip_id)


def switch_mode(session: Session, episode_id: uuid.UUID) -> str:
    setting = session.get(EpisodePromptSetting, episode_id)
    return str(((setting.options_json if setting else None) or {}).get("switch_mode") or "auto")


def join_plan(session: Session, plan: ClipTurnPlan | None) -> tuple[str | None, int | None]:
    """(role, video context) of a stored segment under the Episode's current switch option.

    Only a change of speaker is affected; the first segment and same-speaker continuations keep their stored role.
    A video context of None means the workflow default."""
    if plan is None or plan.segment_index <= 1:
        return None, None
    previous = session.scalar(select(ClipTurnPlan).where(ClipTurnPlan.group_id == plan.group_id,
                                                         ClipTurnPlan.segment_index == plan.segment_index - 1))
    if plan.reason != "turn_split" or previous is None or previous.speaker_key == plan.speaker_key:
        return plan.workflow_role, None
    mode = switch_mode(session, plan.episode_id)
    if mode == "auto" and plan.workflow_role == "START":
        return "START", None
    words = sum(len(t["text"].split()) for t in plan.spec_json.get("dialogue_turns") or [])
    choice = resolve_switch(mode, words)
    if choice == "start":
        return "START", None
    return "SPEAKER_FIX", 5 if choice == "short" else None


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
