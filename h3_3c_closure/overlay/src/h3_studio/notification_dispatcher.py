from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from h3_studio.core.config import AppSettings
from h3_studio.db.models import NotificationDelivery, NotificationEvent
from h3_studio.notification_channels import send_discord, send_mobile, send_telegram
from h3_studio.notification_guard import is_test_notification


async def dispatch_pending_notifications(
    session_factory: sessionmaker[Session], settings: AppSettings
) -> int:
    sent = 0
    with session_factory() as session:
        # A process can die after claiming a delivery but before the network
        # call returns.  Reclaim only leases old enough to be unambiguously
        # abandoned; fresh SENDING rows remain protected from duplicates.
        reclaim_before = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5)
        session.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.status == "SENDING",
                NotificationDelivery.claimed_at.is_not(None),
                NotificationDelivery.claimed_at < reclaim_before,
            )
            .values(status="FAILED", claimed_at=None, error_message="reclaimed after dispatcher restart")
        )
        # "desktop" has no sender: the desktop app reads notifications through the
        # API.  Left PENDING, those rows fill the batch below forever and newer
        # remote deliveries are never reached.
        session.execute(
            update(NotificationDelivery)
            .where(
                NotificationDelivery.channel == "desktop",
                NotificationDelivery.status == "PENDING",
            )
            .values(status="SKIPPED")
        )
        session.commit()
        events = session.scalars(
            select(NotificationEvent)
            .join(NotificationDelivery)
            .where(NotificationDelivery.status.in_(("PENDING", "FAILED")))
            .order_by(NotificationEvent.created_at)
            .limit(25)
        ).unique().all()
        event_ids = [event.id for event in events]
    for event_id in event_ids:
        with session_factory() as session:
            event = session.get(NotificationEvent, event_id)
            if event is None:
                continue
            delivery = dict(event.delivery_json or {})
            for channel, sender in (
                ("telegram", send_telegram),
                ("discord", send_discord),
                ("mobile", send_mobile),
            ):
                if channel not in (event.channels_json or []):
                    continue
                receipt = session.scalar(
                    select(NotificationDelivery).where(
                        NotificationDelivery.notification_id == event.id,
                        NotificationDelivery.channel == channel,
                    )
                )
                if receipt is None:
                    receipt = NotificationDelivery(
                        notification_id=event.id, channel=channel, status="PENDING"
                    )
                    session.add(receipt)
                    session.flush()
                if receipt.status == "SENT" or delivery.get(channel) == "SENT":
                    continue
                # H3-3c0b: last gate before any network I/O. Test notifications are never sent to Discord/Telegram
                # and are recorded as SKIPPED (not SENT), so a post-restart backlog can never reach a public channel.
                if receipt.status in ("PENDING", "FAILED") and is_test_notification(session, event):
                    receipt.status = "SKIPPED"
                    receipt.error_message = "test_guard"
                    delivery[channel] = "SKIPPED"
                    event.delivery_json = dict(delivery)
                    event.target_json = {**(event.target_json or {}), "test_run": True}
                    session.commit()
                    continue
                # Claim in a short transaction before network I/O. This keeps
                # two dispatcher processes from POSTing the same event.
                claim_result = session.execute(
                    update(NotificationDelivery)
                    .where(
                        NotificationDelivery.id == receipt.id,
                        NotificationDelivery.status.in_(("PENDING", "FAILED")),
                    )
                    .values(
                        status="SENDING",
                        claimed_at=datetime.now(UTC),
                        attempt_count=NotificationDelivery.attempt_count + 1,
                    )
                )
                claimed = int(getattr(claim_result, "rowcount", 0) or 0)
                if claimed != 1:
                    session.rollback()
                    continue
                session.commit()
                with session_factory() as send_session:
                    send_event = send_session.get(NotificationEvent, event.id)
                if send_event is None:
                    continue
                receipt_hash = hashlib.sha256(
                    f"{send_event.event_key}:{send_event.title}:{send_event.body}".encode()
                ).hexdigest()
                try:
                    if channel == "discord":
                        result = await send_discord(
                            send_event,
                            settings,
                            existing_message_id=receipt.external_message_id,
                        )
                    else:
                        result = await sender(send_event, settings)
                except Exception as exc:
                    with session_factory() as failed_session:
                        failed = failed_session.get(NotificationDelivery, receipt.id)
                        if failed is not None:
                            failed.status = "FAILED"
                            failed.error_message = str(exc)[:500]
                            failed.payload_hash = receipt_hash
                            failed_session.commit()
                else:
                    with session_factory() as sent_session:
                        delivered = sent_session.get(NotificationDelivery, receipt.id)
                        delivered_event = sent_session.get(NotificationEvent, event.id)
                        if delivered is not None:
                            delivered.status = "SENT"
                            delivered.sent_at = datetime.now(UTC).replace(tzinfo=None)
                            delivered.payload_hash = receipt_hash
                            if channel == "discord" and isinstance(result, dict):
                                if result.get("id"):
                                    delivered.external_message_id = str(result["id"])
                                if result.get("channel_id"):
                                    delivered.external_channel_id = str(result["channel_id"])
                        if delivered_event is not None:
                            updated = dict(delivered_event.delivery_json or {})
                            updated[channel] = "SENT"
                            if channel == "discord" and isinstance(result, dict) and result.get("id"):
                                updated["discord_message_id"] = str(result["id"])
                            delivered_event.delivery_json = updated
                        sent_session.commit()
                    sent += 1
    return sent


async def run_notification_dispatch_loop(
    session_factory: sessionmaker[Session], settings: AppSettings, stop_event: asyncio.Event
) -> None:
    while not stop_event.is_set():
        await dispatch_pending_notifications(session_factory, settings)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5)
        except TimeoutError:
            continue
