"""H3-3c0b: the dispatcher's last gate must never post test notifications (incl. post-restart backlog)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

import h3_studio.notification_channels as nc
import h3_studio.notification_dispatcher as nd
from h3_studio.core.config import AppSettings
from h3_studio.db.base import Base
from h3_studio.db.models import Episode, NotificationDelivery, NotificationEvent, Project
from h3_studio.main import create_app
from h3_studio.notifications import enqueue_notification


def _env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", tmp_path / "no_such.flag")
    monkeypatch.delenv("H3_TEST_RUN", raising=False)
    app = create_app(AppSettings(
        database_url=f"sqlite:///{(tmp_path / 'g.db').as_posix()}", environment="test", project_root=tmp_path,
        discord_enabled=False, telegram_enabled=False, notification_action_secret="s" * 32,
    ))
    Base.metadata.create_all(app.state.engine)
    calls: list[str] = []

    async def fake_discord(event, settings, *, existing_message_id=None):
        calls.append(event.event_key)
        return {"id": "1", "channel_id": "2"}

    monkeypatch.setattr(nd, "send_discord", fake_discord)
    return app, calls


def _episodes(session: Session):
    proj = Project(slug=f"p-{uuid.uuid4().hex[:6]}", name="Guard", settings_json={})
    real = Episode(project=proj, episode_number=1, title="real", target_runtime_sec=60, settings_json={})
    arch = Episode(project=proj, episode_number=2, title="old test", target_runtime_sec=60, settings_json={})
    session.add_all([proj, real, arch])
    session.commit()
    return real, arch


def _status(session: Session, key: str) -> NotificationDelivery:
    return session.scalar(
        select(NotificationDelivery).join(NotificationEvent).where(NotificationEvent.event_key == key)
    )


def _run(app) -> int:
    return asyncio.run(nd.dispatch_pending_notifications(app.state.session_factory, app.state.settings))


def test_qc_complete_unmarked_but_episode_archived_is_skipped(tmp_path: Path, monkeypatch) -> None:
    app, calls = _env(tmp_path, monkeypatch)
    with app.state.session_factory() as s:
        real, arch = _episodes(s)
        # QC_COMPLETE-shaped: no episode_id on the event, only the target (test_run NOT set at enqueue time)
        ev = enqueue_notification(s, event_key="qc-1", event_type="QC_COMPLETE", title="Automatic QC PASS", body="b",
                                  target={"episode_id": str(arch.id)}, channels=("discord",))
        assert ev.target_json.get("test_run") is not True
        arch.archived_at = datetime.now(UTC)  # archived afterwards, as in E2E-3
        s.commit()
    assert _run(app) == 0 and calls == []
    with app.state.session_factory() as s:
        d = _status(s, "qc-1")
        assert d.status == "SKIPPED" and d.error_message == "test_guard"


def test_target_test_run_true_is_skipped(tmp_path: Path, monkeypatch) -> None:
    app, calls = _env(tmp_path, monkeypatch)
    with app.state.session_factory() as s:
        enqueue_notification(s, event_key="t-1", event_type="QC_QUEUED", title="t", body="b",
                             target={"test_run": True}, channels=("discord",))
        s.commit()
    assert _run(app) == 0 and calls == []
    with app.state.session_factory() as s:
        assert _status(s, "t-1").status == "SKIPPED"


def test_expired_flag_but_archived_episode_is_skipped(tmp_path: Path, monkeypatch) -> None:
    app, calls = _env(tmp_path, monkeypatch)
    flag = tmp_path / "expired.flag"
    with app.state.session_factory() as s:
        real, arch = _episodes(s)
        flag.write_text(json.dumps({"until_epoch": time.time() - 3600, "episode_ids": [str(arch.id)]}))
        monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
        enqueue_notification(s, event_key="x-1", event_type="REVIEW_PENDING", title="t", body="b",
                             target={"episode_id": str(arch.id)}, episode_id=arch.id, channels=("discord",))
        arch.archived_at = datetime.now(UTC)
        s.commit()
    assert _run(app) == 0 and calls == []


def test_real_episode_notification_is_still_sent(tmp_path: Path, monkeypatch) -> None:
    app, calls = _env(tmp_path, monkeypatch)
    with app.state.session_factory() as s:
        real, arch = _episodes(s)
        enqueue_notification(s, event_key="real-1", event_type="REVIEW_PENDING", title="t", body="b",
                             target={"episode_id": str(real.id)}, episode_id=real.id, channels=("discord",))
        s.commit()
    assert _run(app) == 1 and calls == ["real-1"]
    with app.state.session_factory() as s:
        assert _status(s, "real-1").status == "SENT"


def test_restart_backlog_of_archived_test_episode_sends_nothing(tmp_path: Path, monkeypatch) -> None:
    app, calls = _env(tmp_path, monkeypatch)
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=10)
    with app.state.session_factory() as s:
        real, arch = _episodes(s)
        for i in range(30):
            ev = enqueue_notification(s, event_key=f"b-{i}", event_type="QC_COMPLETE" if i % 2 else "QC_QUEUED",
                                      title="t", body="b", target={"episode_id": str(arch.id)}, channels=("discord", "telegram"))
            ev.created_at = old + timedelta(seconds=i)
        arch.archived_at = datetime.now(UTC)
        s.commit()
    for _ in range(3):  # several dispatcher rounds after "restart"
        assert _run(app) == 0
    assert calls == []
    with app.state.session_factory() as s:
        rows = s.scalars(select(NotificationDelivery).where(NotificationDelivery.channel.in_(("discord", "telegram")))).all()
        assert rows and all(r.status == "SKIPPED" and r.error_message == "test_guard" for r in rows)


def test_enqueue_resolves_episode_from_clip_only() -> None:
    import inspect
    import h3_studio.notifications as n
    assert "session.get(Clip, clip_id)" in inspect.getsource(n.enqueue_notification)
