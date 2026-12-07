from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate, Clip, Episode, NotificationDelivery, NotificationEvent


def enqueue_notification(
    session: Session,
    *,
    event_key: str,
    event_type: str,
    title: str,
    body: str,
    target: dict[str, Any] | None = None,
    severity: str = "INFO",
    channels: tuple[str, ...] = ("desktop", "telegram", "discord"),
    project_id: uuid.UUID | None = None,
    episode_id: uuid.UUID | None = None,
    clip_id: uuid.UUID | None = None,
    candidate_id: uuid.UUID | None = None,
    state_revision: int | None = None,
) -> NotificationEvent:
    # A query does not see pending ORM objects until the next flush.  Check the
    # unit of work first so two callers in one transaction remain idempotent,
    # then retain the database lookup for already-persisted events.
    for pending in session.new:
        if isinstance(pending, NotificationEvent) and pending.event_key == event_key:
            return pending
    existing = session.scalar(
        select(NotificationEvent).where(NotificationEvent.event_key == event_key)
    )
    if existing is not None:
        return existing
    if candidate_id is None and target and target.get("candidate_id"):
        try:
            candidate = session.get(Candidate, uuid.UUID(str(target["candidate_id"])))
        except (ValueError, TypeError):
            candidate = None
        if candidate is not None:
            candidate_id = candidate.id
            clip_id = candidate.clip.id
            episode_id = candidate.clip.episode_id
            project_id = candidate.clip.episode.project_id
    if episode_id is None and target and target.get("episode_id"):
        try:
            episode_id = uuid.UUID(str(target["episode_id"]))
        except (ValueError, TypeError):
            episode_id = None
    if episode_id is None and clip_id is not None:
        # H3-3c0b: events that only know their clip still resolve the owning Episode (test markers live there).
        clip_obj = session.get(Clip, clip_id)
        if clip_obj is not None:
            episode_id = clip_obj.episode_id
    episode_obj = session.get(Episode, episode_id) if episode_id is not None else None
    if episode_obj is not None and project_id is None:
        project_id = episode_obj.project_id
    target_payload = dict(target or {})
    item = NotificationEvent(
        event_key=event_key,
        event_type=event_type,
        severity=severity,
        title=title,
        body=body,
        target_json=target_payload,
        channels_json=list(channels),
        delivery_json={channel: "PENDING" for channel in channels},
        project_id=project_id,
        episode_id=episode_id,
        clip_id=clip_id,
        candidate_id=candidate_id,
        state_revision=state_revision,
    )
    from h3_studio.notification_channels import is_test_run

    episode_marked_test = bool(
        episode_obj is not None
        and (
            episode_obj.archived_at is not None
            or bool((episode_obj.settings_json or {}).get("test_run"))
        )
    )
    if episode_marked_test or is_test_run(item):
        target_payload = {**target_payload, "test_run": True}
        item.target_json = target_payload
    session.add(item)
    for channel in channels:
        item.deliveries.append(NotificationDelivery(channel=channel, status="PENDING"))
    return item


def enqueue_candidate_review_pending(
    session: Session,
    candidate: Candidate,
    *,
    body: str,
    state_revision: int = 1,
    channels: tuple[str, ...] = ("desktop", "telegram", "discord"),
) -> NotificationEvent:
    """Create the single actionable review event for one Candidate.

    Render workers and API completion paths may both call this helper. The
    event key and database uniqueness make that fan-in idempotent.
    """
    clip = candidate.clip
    episode = clip.episode
    project_id = episode.project_id
    event_key = f"candidate:{candidate.id}:review_pending:v{state_revision}"
    target = {
        "project_id": str(project_id),
        "episode_id": str(episode.id),
        "clip_id": str(clip.id),
        "candidate_id": str(candidate.id),
        "state_revision": state_revision,
    }
    return enqueue_notification(
        session,
        event_key=event_key,
        event_type="REVIEW_PENDING",
        severity="INFO",
        title=f"Clip {clip.clip_index} Candidate {candidate.candidate_number} ready for review",
        body=body,
        target=target,
        channels=channels,
        project_id=project_id,
        episode_id=episode.id,
        clip_id=clip.id,
        candidate_id=candidate.id,
        state_revision=state_revision,
    )


def update_candidate_review_lifecycle(
    session: Session,
    candidate: Candidate,
    *,
    status_text: str,
    body: str,
    source: str | None = None,
    event_id: uuid.UUID | None = None,
) -> NotificationEvent | None:
    """Schedule an in-place update of the Candidate's single review message."""
    if event_id is not None:
        event = session.get(NotificationEvent, event_id)
    else:
        event = session.scalar(
            select(NotificationEvent)
            .where(
                NotificationEvent.candidate_id == candidate.id,
                NotificationEvent.event_type == "REVIEW_PENDING",
            )
            .order_by(NotificationEvent.created_at.desc())
        )
    if event is None:
        return None
    source_label = f" via {source.title()}" if source else ""
    event.title = f"Clip {candidate.clip.clip_index} Candidate {candidate.candidate_number} — {status_text}{source_label}"
    event.body = body
    delivery_json = dict(event.delivery_json or {})
    receipt = session.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.notification_id == event.id,
            NotificationDelivery.channel == "discord",
        )
    )
    if receipt is not None and receipt.external_message_id:
        receipt.status = "PENDING"
        receipt.error_message = None
        receipt.next_attempt_at = None
        delivery_json["discord"] = "PENDING"
    if event.acknowledged_at is None:
        event.acknowledged_at = datetime.now(UTC)
    event.delivery_json = delivery_json
    return event


def reconcile_discord_reviews(
    session: Session,
    settings: object = None,
) -> dict[str, Any]:
    """Reconcile active review Candidates with the notification delivery queue.

    Finds all active REVIEW_PENDING Candidates on unapproved Clips.
    Ensures that each has a corresponding NotificationEvent and PENDING/SENT
    Discord delivery, without sending duplicate messages.
    Also acknowledges stale historical REVIEW_PENDING events for non-actionable candidates.
    """
    from h3_studio.db.models import Clip
    from h3_studio.domain.enums import CandidateStatus

    active_candidates = list(
        session.scalars(
            select(Candidate)
            .join(Clip, Candidate.clip_id == Clip.id)
            .where(
                Candidate.status == CandidateStatus.REVIEW_PENDING,
                Clip.canonical_candidate_id.is_(None),
            )
            .order_by(Candidate.created_at.asc())
        ).all()
    )

    reconciled_count = 0
    for candidate in active_candidates:
        event = session.scalar(
            select(NotificationEvent)
            .where(
                NotificationEvent.candidate_id == candidate.id,
                NotificationEvent.event_type == "REVIEW_PENDING",
            )
            .order_by(NotificationEvent.created_at.desc())
        )
        if event is None:
            enqueue_notification(
                session,
                event_key=f"candidate-review:{candidate.id}",
                event_type="REVIEW_PENDING",
                severity="ACTION_REQUIRED",
                title=f"Clip {candidate.clip.clip_index} Candidate {candidate.candidate_number} Ready for Review",
                body=f"Candidate {candidate.candidate_number} for Clip {candidate.clip.clip_index} is pending human review.",
                target={
                    "candidate_id": str(candidate.id),
                    "clip_id": str(candidate.clip_id),
                    "episode_id": str(candidate.clip.episode_id),
                    "project_id": str(candidate.clip.episode.project_id),
                },
                channels=("desktop", "discord"),
                project_id=candidate.clip.episode.project_id,
                episode_id=candidate.clip.episode_id,
                clip_id=candidate.clip_id,
                candidate_id=candidate.id,
            )
            reconciled_count += 1
        else:
            receipt = session.scalar(
                select(NotificationDelivery).where(
                    NotificationDelivery.notification_id == event.id,
                    NotificationDelivery.channel == "discord",
                )
            )
            if receipt is None:
                receipt = NotificationDelivery(
                    notification_id=event.id,
                    channel="discord",
                    status="PENDING",
                )
                session.add(receipt)
                reconciled_count += 1
            elif receipt.status == "FAILED":
                receipt.status = "PENDING"
                receipt.error_message = None
                receipt.claimed_at = None
                receipt.next_attempt_at = None
                reconciled_count += 1

    # Sweep stale historical review notifications whose candidates are no longer actionable
    stale_acknowledged_count = 0
    open_review_events = list(
        session.scalars(
            select(NotificationEvent).where(
                NotificationEvent.event_type == "REVIEW_PENDING",
                NotificationEvent.acknowledged_at.is_(None),
            )
        ).all()
    )
    for rev_event in open_review_events:
        cand = session.get(Candidate, rev_event.candidate_id) if rev_event.candidate_id else None
        is_stale = (
            cand is None
            or cand.status != CandidateStatus.REVIEW_PENDING
            or cand.superseded_at is not None
            or bool(cand.clip and cand.clip.canonical_candidate_id is not None)
        )
        if is_stale:
            rev_event.acknowledged_at = datetime.now(UTC)
            delivery_json = dict(rev_event.delivery_json or {})
            delivery_json["acknowledged"] = "AUTO_RECONCILED"
            rev_event.delivery_json = delivery_json
            stale_acknowledged_count += 1

    session.flush()
    return {
        "reconciled_count": reconciled_count,
        "active_candidates_count": len(active_candidates),
        "stale_acknowledged_count": stale_acknowledged_count,
    }


def list_notifications(session: Session, *, unread_only: bool = False) -> list[NotificationEvent]:
    query = select(NotificationEvent).order_by(NotificationEvent.created_at.desc())
    if unread_only:
        query = query.where(NotificationEvent.acknowledged_at.is_(None))
    return list(session.scalars(query).all())


def acknowledge_notification(
    session: Session, notification_id: uuid.UUID
) -> NotificationEvent | None:
    item = session.get(NotificationEvent, notification_id)
    if item is not None and item.acknowledged_at is None:
        item.acknowledged_at = datetime.now(UTC)
        delivery = dict(item.delivery_json or {})
        delivery["acknowledged"] = "YES"
        item.delivery_json = delivery
    return item
