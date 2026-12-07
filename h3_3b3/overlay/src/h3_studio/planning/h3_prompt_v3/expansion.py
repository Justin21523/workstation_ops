"""Backend turn expansion: one multi-voice ClipSpec becomes a run of PLANNED Clips with stored per-turn specs."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, ClipTurnPlan, PromptCharacter
from h3_studio.domain.enums import ClipStatus
from h3_studio.planning.h3_prompt_v3.apply import uses_v31
from h3_studio.planning.h3_prompt_v3.compiler import FPS, V31Error
from h3_studio.planning.h3_prompt_v3.turns import expand_spec


def turn_plan(session: Session, clip_id: uuid.UUID) -> ClipTurnPlan | None:
    return session.get(ClipTurnPlan, clip_id)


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
    segments = expand_spec(spec, characters)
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
    seconds = {r.clip_id: (r.estimated_frames - (22 if r.workflow_role in ("CONTINUE", "SPEAKER_FIX") else 0)) / FPS for r in rows}
    accepted = set(session.scalars(select(Clip.id).where(Clip.episode_id == episode_id, Clip.status == ClipStatus.ACCEPTED)))
    return {"turn_clips": len(rows), "estimated_seconds": round(sum(seconds.values()), 3),
            "pending_seconds": round(sum(v for k, v in seconds.items() if k not in accepted), 3)}
