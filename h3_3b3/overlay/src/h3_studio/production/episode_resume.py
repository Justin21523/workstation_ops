from __future__ import annotations

import uuid
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode
from h3_studio.domain.enums import ClipStatus
from h3_studio.domain.invariants import (
    DomainInvariantError,
    validate_canonical_candidate,
)


class EpisodeResumeError(ValueError):
    """Raised when canonical Episode resume authority is inconsistent."""


def actual_ending_state_needs_audit(state: dict[str, Any]) -> bool:
    """Return true for the structured approval form with no observed details."""
    if not {
        "character_states",
        "camera",
        "camera_state",
        "environment_state",
        "continuity_notes",
        "story_state",
    }.intersection(state):
        return False
    character_states = state.get("character_states")
    nested_values: list[Any] = []
    if isinstance(character_states, dict):
        for character in character_states.values():
            if isinstance(character, dict):
                nested_values.extend(character.values())
    camera = state.get("camera")
    if isinstance(camera, dict):
        nested_values.extend(camera.values())
    nested_values.extend(
        value for key, value in state.items() if key in {"continuity_notes", "story_state"}
    )
    for key in ("camera_state", "environment_state"):
        value = state.get(key)
        if isinstance(value, dict):
            nested_values.extend(value.values())
        elif value is not None:
            nested_values.append(value)

    def has_value(value: Any) -> bool:
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, dict):
            return any(has_value(item) for item in value.values())
        return value is not None

    return not any(has_value(value) for value in nested_values)


@dataclass(frozen=True, slots=True)
class EpisodeResumePoint:
    """
    Immutable production resume authority derived only from canonical DB state.

    resume_clip_id is the already-existing Clip N+1 when one exists. It may be
    None when the next Clip has not yet been created.
    """

    episode_id: uuid.UUID
    next_clip_index: int
    resume_clip_id: uuid.UUID | None
    last_canonical_clip_id: uuid.UUID | None
    last_canonical_candidate_id: uuid.UUID | None
    canonical_latent_path: str | None
    actual_ending_state: dict[str, Any]


def resolve_episode_resume_point(
    session: Session,
    episode_id: uuid.UUID,
) -> EpisodeResumePoint:
    """
    Resolve where production must resume using Episode canonical authority.

    This function deliberately does not use Episode.current_clip_id, the most
    recent Candidate, RenderJob ordering, or mutable Candidate latent paths.

    If the Episode has no canonical Clip yet, production resumes at Clip 1.

    Otherwise:
      - Episode.last_canonical_clip_id must identify an ACCEPTED Clip;
      - that Clip must own an APPROVED canonical Candidate;
      - the Candidate must have a promoted canonical_latent_path;
      - the Clip must have a non-empty actual ending state;
      - an existing Clip N+1 must explicitly reference that canonical Clip N.
    """

    episode = session.get(Episode, episode_id)
    if episode is None:
        raise EpisodeResumeError("episode does not exist")

    if episode.last_canonical_clip_id is None:
        resume_clip = _find_clip(
            session,
            episode.id,
            1,
        )

        if resume_clip is not None and resume_clip.previous_canonical_clip_id is not None:
            raise EpisodeResumeError("Clip 1 must not reference a previous canonical clip")

        return EpisodeResumePoint(
            episode_id=episode.id,
            next_clip_index=1,
            resume_clip_id=(resume_clip.id if resume_clip is not None else None),
            last_canonical_clip_id=None,
            last_canonical_candidate_id=None,
            canonical_latent_path=None,
            actual_ending_state={},
        )

    last_canonical_clip = session.get(
        Clip,
        episode.last_canonical_clip_id,
    )
    if last_canonical_clip is None:
        raise EpisodeResumeError("episode last canonical clip does not exist")

    if last_canonical_clip.episode_id != episode.id:
        raise EpisodeResumeError("episode last canonical clip belongs to another episode")

    if last_canonical_clip.status is not ClipStatus.ACCEPTED:
        raise EpisodeResumeError("episode last canonical clip must be ACCEPTED")

    if last_canonical_clip.canonical_candidate_id is None:
        raise EpisodeResumeError("episode last canonical clip has no canonical candidate")

    canonical_candidate = session.get(
        Candidate,
        last_canonical_clip.canonical_candidate_id,
    )
    if canonical_candidate is None:
        raise EpisodeResumeError("episode canonical candidate does not exist")

    try:
        validate_canonical_candidate(
            last_canonical_clip,
            canonical_candidate,
        )
    except DomainInvariantError as exc:
        raise EpisodeResumeError(f"invalid episode canonical candidate: {exc}") from exc

    canonical_latent_path = (canonical_candidate.canonical_latent_path or "").strip()
    if not canonical_latent_path:
        raise EpisodeResumeError("episode canonical candidate has no promoted canonical latent")

    actual_ending_state = deepcopy(last_canonical_clip.actual_ending_state_json)
    if not actual_ending_state:
        raise EpisodeResumeError("episode last canonical clip has no actual ending state")

    next_clip_index = last_canonical_clip.clip_index + 1
    resume_clip = _find_clip(
        session,
        episode.id,
        next_clip_index,
    )

    if resume_clip is not None:
        if resume_clip.status is ClipStatus.ACCEPTED:
            raise EpisodeResumeError(
                "episode last canonical pointer is stale; the next Clip is already ACCEPTED"
            )

        if resume_clip.previous_canonical_clip_id != last_canonical_clip.id:
            raise EpisodeResumeError(
                "resume Clip must explicitly reference Episode.last_canonical_clip_id"
            )

    return EpisodeResumePoint(
        episode_id=episode.id,
        next_clip_index=next_clip_index,
        resume_clip_id=(resume_clip.id if resume_clip is not None else None),
        last_canonical_clip_id=last_canonical_clip.id,
        last_canonical_candidate_id=canonical_candidate.id,
        canonical_latent_path=canonical_latent_path,
        actual_ending_state=actual_ending_state,
    )


def _find_clip(
    session: Session,
    episode_id: uuid.UUID,
    clip_index: int,
) -> Clip | None:
    return session.scalar(
        select(Clip).where(
            Clip.episode_id == episode_id,
            Clip.clip_index == clip_index,
        )
    )
