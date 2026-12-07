from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Clip, Episode
from h3_studio.story.schemas import PacingReport


def evaluate_episode_pacing(session: Session, episode_id: uuid.UUID) -> PacingReport:
    episode = session.get(Episode, episode_id)
    if episode is None:
        raise ValueError("episode does not exist")
    accepted = list(
        session.scalars(
            select(Clip)
            .where(Clip.episode_id == episode_id, Clip.status == "ACCEPTED")
            .order_by(Clip.clip_index)
        )
    )
    codes: list[str] = []
    reasons: list[str] = []
    metrics = {
        "accepted_clip_count": float(len(accepted)),
        "target_runtime_sec": float(episode.target_runtime_sec),
    }
    if not accepted:
        return PacingReport(
            status="PASS",
            metrics=metrics,
            recommended_action="Accept the first canonical Clip before evaluating pacing.",
        )
    recent = accepted[-5:]
    if len(recent) >= 5:
        fingerprints = [repr(clip.actual_ending_state_json) for clip in recent]
        if len(set(fingerprints)) == 1:
            codes.append("MICRO_ACTION_REPETITION")
            reasons.append("Five accepted Clips have identical actual ending state.")
    beats = [clip.beat for clip in accepted if clip.beat is not None]
    if beats:
        current = beats[-1]
        count = sum(1 for clip in accepted if clip.beat_id == current.id)
        metrics["current_beat_accepted_clips"] = float(count)
        metrics["current_beat_target_budget"] = float(current.target_clip_budget)
        metrics["current_beat_max_budget"] = float(current.max_clip_budget)
        if count > current.max_clip_budget:
            codes.append("BEAT_OVER_BUDGET")
            reasons.append("Current Beat exceeded its maximum clip budget.")
        elif count > current.target_clip_budget:
            codes.append("BEAT_OVER_TARGET")
            reasons.append("Current Beat exceeded its target clip budget.")
    if "BEAT_OVER_BUDGET" in codes or "MICRO_ACTION_REPETITION" in codes:
        status = "BLOCKED"
        action = "Replan the Beat or confirm its exit condition before continuing."
    elif codes:
        status = "WARNING"
        action = "Review pacing and confirm the next Clip deliberately."
    else:
        status = "PASS"
        action = "Continue planning from the latest approved canonical state."
    return PacingReport(
        status=status,
        codes=tuple(codes),
        metrics=metrics,
        reasons=tuple(reasons),
        recommended_action=action,
    )
