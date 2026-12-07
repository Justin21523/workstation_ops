"""H3-3c0b: last-line test-run guard for the notification dispatcher.

A notification belongs to a test when any of these holds: the process/flag-file/target test markers of
``notification_channels.is_test_run``, or the owning Episode (resolved event -> episode, else clip -> episode,
else candidate -> clip -> episode) is archived or carries ``settings_json.test_run``.  The Episode lookup is
what catches events queued before the flag file existed or after it expired (e.g. a backlog sent after a restart).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, NotificationEvent
from h3_studio.notification_channels import is_test_run


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def episode_for_event(session: Session, event: NotificationEvent) -> Episode | None:
    target = event.target_json or {}
    episode_id = _uuid(event.episode_id) or _uuid(target.get("episode_id"))
    if episode_id is None:
        clip_id = _uuid(event.clip_id) or _uuid(target.get("clip_id"))
        clip = session.get(Clip, clip_id) if clip_id else None
        if clip is None:
            candidate_id = _uuid(event.candidate_id) or _uuid(target.get("candidate_id"))
            candidate = session.get(Candidate, candidate_id) if candidate_id else None
            clip = candidate.clip if candidate is not None else None
        episode_id = clip.episode_id if clip is not None else None
    return session.get(Episode, episode_id) if episode_id else None


def is_test_notification(session: Session, event: NotificationEvent) -> bool:
    if is_test_run(event) or (event.target_json or {}).get("test_run") is True:
        return True
    episode = episode_for_event(session, event)
    return bool(
        episode is not None
        and (episode.archived_at is not None or bool((episode.settings_json or {}).get("test_run")))
    )
