from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from h3_studio.db.models import Beat, Clip, Episode
from h3_studio.domain.enums import ClipStatus
from h3_studio.production.planning_integrity import planning_fingerprint, planning_snapshot

router = APIRouter(prefix="/planning", tags=["planned-clips"])


class PlannedClipCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    beat_id: uuid.UUID
    purpose: str | None = None
    expected_first_speaker: str | None = None
    expected_last_speaker: str | None = None
    expected_ending_state: dict[str, Any] = Field(default_factory=dict)


class PlannedClipUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    purpose: str | None = None
    expected_first_speaker: str | None = None
    expected_last_speaker: str | None = None
    expected_ending_state: dict[str, Any] | None = None


class PlannedClipReorder(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ordered_ids: list[uuid.UUID] = Field(min_length=1)


def _response(clip: Clip) -> dict[str, object]:
    return {
        "id": clip.id,
        "episode_id": clip.episode_id,
        "clip_index": clip.clip_index,
        "beat_id": clip.beat_id,
        "scene_id": clip.scene_id,
        "act_id": clip.act_id,
        "status": clip.status,
        "purpose": clip.purpose,
        "expected_first_speaker": clip.expected_first_speaker,
        "expected_last_speaker": clip.expected_last_speaker,
        "expected_ending_state": dict(clip.expected_ending_state_json or {}),
        "planning_fingerprint": clip.planning_fingerprint,
        "planning_snapshot_available": clip.planning_snapshot_json is not None,
        "candidate_count": len(clip.candidates),
        "canonical_candidate_id": clip.canonical_candidate_id,
    }


def _next_index(session: Any, episode_id: uuid.UUID) -> int:
    clips = session.scalars(
        select(Clip).where(Clip.episode_id == episode_id).order_by(Clip.clip_index)
    ).all()
    return (clips[-1].clip_index + 1) if clips else 1


@router.post("/episodes/{episode_id}/clips", status_code=status.HTTP_201_CREATED)
def create_planned_clip(
    episode_id: uuid.UUID, payload: PlannedClipCreate, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        episode = session.get(Episode, episode_id)
        beat = session.get(Beat, payload.beat_id)
        if episode is None or beat is None or beat.scene.act.episode_id != episode.id:
            raise HTTPException(status_code=404, detail="episode or beat does not exist")
        clip = Clip(
            episode_id=episode.id,
            act_id=beat.scene.act_id,
            scene_id=beat.scene_id,
            beat_id=beat.id,
            clip_index=_next_index(session, episode.id),
            status=ClipStatus.PLANNED,
            purpose=payload.purpose,
            expected_first_speaker=payload.expected_first_speaker,
            expected_last_speaker=payload.expected_last_speaker,
            expected_ending_state_json=payload.expected_ending_state,
        )
        clip.planning_snapshot_json = planning_snapshot(episode, beat)
        clip.planning_fingerprint = planning_fingerprint(clip.planning_snapshot_json)
        session.add(clip)
        session.commit()
        session.refresh(clip)
        return _response(clip)


@router.patch("/clips/{clip_id}")
def update_planned_clip(
    clip_id: uuid.UUID, payload: PlannedClipUpdate, request: Request
) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(status_code=404, detail="clip does not exist")
        if clip.canonical_candidate_id is not None:
            raise HTTPException(status_code=409, detail="canonical clip planning is immutable")
        for key in ("purpose", "expected_first_speaker", "expected_last_speaker"):
            value = getattr(payload, key)
            if value is not None:
                setattr(clip, key, value)
        if payload.expected_ending_state is not None:
            clip.expected_ending_state_json = payload.expected_ending_state
        session.commit()
        session.refresh(clip)
        return _response(clip)


@router.post("/clips/{clip_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_planned_clip(clip_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        source = session.get(Clip, clip_id)
        if source is None:
            raise HTTPException(status_code=404, detail="clip does not exist")
        if source.canonical_candidate_id is not None:
            raise HTTPException(status_code=409, detail="canonical clip cannot be duplicated")
        clip = Clip(
            episode_id=source.episode_id,
            act_id=source.act_id,
            scene_id=source.scene_id,
            beat_id=source.beat_id,
            clip_index=_next_index(session, source.episode_id),
            status=ClipStatus.PLANNED,
            purpose=source.purpose,
            expected_ending_state_json=dict(source.expected_ending_state_json or {}),
            expected_first_speaker=source.expected_first_speaker,
            expected_last_speaker=source.expected_last_speaker,
            planning_snapshot_json=dict(source.planning_snapshot_json or {}),
            planning_fingerprint=source.planning_fingerprint,
        )
        session.add(clip)
        session.commit()
        session.refresh(clip)
        return _response(clip)


@router.post("/episodes/{episode_id}/clips/reorder")
def reorder_planned_clips(
    episode_id: uuid.UUID, payload: PlannedClipReorder, request: Request
) -> list[dict[str, object]]:
    with request.app.state.session_factory() as session:
        clips = session.scalars(select(Clip).where(Clip.episode_id == episode_id)).all()
        by_id = {clip.id: clip for clip in clips}
        if len(payload.ordered_ids) != len(clips) or set(payload.ordered_ids) != set(by_id):
            raise HTTPException(
                status_code=422, detail="ordered_ids must contain every episode clip exactly once"
            )
        for index, clip_id in enumerate(payload.ordered_ids, start=1):
            by_id[clip_id].clip_index = 1000000 + index
        session.flush()
        for index, clip_id in enumerate(payload.ordered_ids, start=1):
            by_id[clip_id].clip_index = index
        session.commit()
        return [_response(by_id[clip_id]) for clip_id in payload.ordered_ids]


@router.delete("/clips/{clip_id}")
def delete_planned_clip(clip_id: uuid.UUID, request: Request) -> dict[str, object]:
    with request.app.state.session_factory() as session:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise HTTPException(status_code=404, detail="clip does not exist")
        if clip.canonical_candidate_id is not None or clip.candidates:
            raise HTTPException(
                status_code=409,
                detail="clip has render dependencies; archive or recover it instead",
            )
        session.delete(clip)
        session.commit()
        return {"id": clip_id, "deleted": True}


@router.post("/beats/{beat_id}/clips", status_code=status.HTTP_201_CREATED)
def plan_beat_clips(beat_id: uuid.UUID, request: Request) -> list[dict[str, object]]:
    with request.app.state.session_factory() as session:
        beat = session.get(Beat, beat_id)
        if beat is None:
            raise HTTPException(status_code=404, detail="beat does not exist")
        episode_id = beat.scene.act.episode_id
        episode = beat.scene.act.episode
        existing = len(session.scalars(select(Clip).where(Clip.beat_id == beat.id)).all())
        target = max(beat.target_clip_budget - existing, 0)
        created: list[Clip] = []
        for _ in range(target):
            clip = Clip(
                episode_id=episode_id,
                act_id=beat.scene.act_id,
                scene_id=beat.scene_id,
                beat_id=beat.id,
                clip_index=_next_index(session, episode_id) + len(created),
                status=ClipStatus.PLANNED,
            )
            session.add(clip)
            created.append(clip)
            snapshot = planning_snapshot(episode, beat)
            clip.planning_snapshot_json = snapshot
            clip.planning_fingerprint = planning_fingerprint(snapshot)
        session.commit()
        return [_response(clip) for clip in created]
