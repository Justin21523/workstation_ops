"""M13-4c: desktop deliveries must not stay PENDING (they starved the dispatcher), and the shared bot must
leave application commands that are not h3-* to the other client."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

import h3_studio.notification_bots as bots
from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import NotificationDelivery
from h3_studio.main import create_app
from h3_studio.notification_dispatcher import dispatch_pending_notifications
from h3_studio.notifications import enqueue_notification


def _settings(tmp_path: Path, **extra) -> AppSettings:
    return AppSettings(
        database_url=f"sqlite:///{(tmp_path / 'm13_4c.db').as_posix()}", environment="test", project_root=tmp_path,
        notification_action_secret="test-secret-m13-4c-32bytes-padding!!", **extra,
    )


def test_desktop_rows_do_not_starve_newer_notifications(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, discord_enabled=False, telegram_enabled=False))
    Base.metadata.create_all(app.state.engine)
    factory = app.state.session_factory
    start = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
    with factory() as session:
        for index in range(30):  # more than the dispatcher's batch of 25
            event = enqueue_notification(session, event_key=f"old-{index}", event_type="SYSTEM", title="t", body="b",
                                         channels=("desktop",))
            event.created_at = start + timedelta(seconds=index)
        newest = enqueue_notification(session, event_key="newest", event_type="SYSTEM", title="t", body="b",
                                      channels=("desktop", "discord"))
        session.commit()
        newest_id = newest.id

    asyncio.run(dispatch_pending_notifications(factory, app.state.settings))

    with factory() as session:
        status = {d.channel: d.status for d in session.scalars(
            select(NotificationDelivery).where(NotificationDelivery.notification_id == newest_id))}
        pending_desktop = session.scalars(select(NotificationDelivery).where(
            NotificationDelivery.channel == "desktop", NotificationDelivery.status == "PENDING")).all()
    assert status == {"desktop": "SKIPPED", "discord": "SENT"}
    assert pending_desktop == []


def test_only_h3_commands_are_answered(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path, discord_enabled=True, discord_bot_token="t", discord_application_id="1",
                         discord_channel_id="2", discord_guild_id="3", discord_allowed_user_ids=("42",))
    stop = asyncio.Event()

    def interaction(name: str, number: str) -> dict:
        return {"op": 0, "t": "INTERACTION_CREATE", "d": {"id": number, "token": "tok" + number, "type": 2,
                "guild_id": "3", "member": {"user": {"id": "42"}, "roles": []}, "data": {"name": name}}}

    incoming = [{"op": 10, "d": {"heartbeat_interval": 60000}}, {"op": 0, "t": "READY", "d": {}},
                interaction("status", "100"), interaction("h3-status", "200")]

    class Socket:
        async def recv(self):
            if incoming:
                return json.dumps(incoming.pop(0))
            stop.set()
            await asyncio.sleep(3600)

        async def send(self, _payload):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    posts: list[str] = []

    class Response:
        is_success = True

        def json(self):
            return {"url": "wss://example.invalid"}

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, *_a, **_k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, *_a, **_k):
            return Response()

        async def put(self, *_a, **_k):
            return Response()

        async def post(self, url, **_k):
            posts.append(url)
            return Response()

    import websockets

    monkeypatch.setattr(websockets, "connect", lambda *_a, **_k: Socket())
    monkeypatch.setattr(bots.httpx, "AsyncClient", Client)

    async def status_payload(_settings):
        return {"content": "ok"}

    monkeypatch.setattr(bots, "_discord_status_payload", status_payload)
    monkeypatch.setattr(bots, "_discord_review_payload", status_payload)
    asyncio.run(asyncio.wait_for(bots._run_discord_session(settings, stop), timeout=30))

    assert not [u for u in posts if "/100/" in u or "tok100" in u]
    assert len([u for u in posts if "/interactions/200/" in u]) == 1
    assert len([u for u in posts if u.endswith("/tok200")]) == 1
