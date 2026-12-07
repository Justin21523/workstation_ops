"""H3-3c0 regression tests: prevent test-run Discord leaks on assembly and delayed QC notifications."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import h3_studio.api.routes.assembly as assembly_route
import h3_studio.notification_channels as nc
from h3_studio.core.config import AppSettings, get_settings
from h3_studio.db.base import Base
from h3_studio.db.models import AssemblyRun, Episode, NotificationEvent, Project
from h3_studio.db.session import create_database_engine
from h3_studio.main import create_app
from h3_studio.notifications import enqueue_notification
from h3_studio.production.candidate_recovery import RecoverySummary


def _settings(tmp_path: Path) -> AppSettings:
    return AppSettings(
        environment="test",
        project_root=tmp_path,
        database_url=f"sqlite:///{(tmp_path / 'guard.db').as_posix()}",
        discord_enabled=True,
        discord_bot_token="fake-token",
        discord_channel_id="1234567890",
        telegram_enabled=False,
        mobile_notifications_enabled=False,
        notification_action_secret="s" * 32,
    )


def test_is_test_run_matches_episode_ids_for_clip_less_assembly_events(
    tmp_path: Path, monkeypatch
) -> None:
    flag = tmp_path / "test_run.flag"
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
    monkeypatch.delenv("H3_TEST_RUN", raising=False)

    ep_test = uuid.uuid4()
    ep_real = uuid.uuid4()
    clip_other = uuid.uuid4()
    flag.write_text(
        json.dumps(
            {
                "until_epoch": time.time() + 600,
                "clip_ids": [str(clip_other)],
                "episode_ids": [str(ep_test)],
            }
        )
    )
    assembly_ev = NotificationEvent(
        event_key=f"assembly-test-{uuid.uuid4()}",
        event_type="ASSEMBLY_FAILED",
        severity="ERROR",
        title="Episode preview failed",
        body="preview failed",
        target_json={"episode_id": str(ep_test)},
        channels_json=["discord"],
        delivery_json={"discord": "PENDING"},
        episode_id=None,
        clip_id=None,
    )
    assert nc.is_test_run(assembly_ev) is True

    real_ev = NotificationEvent(
        event_key=f"assembly-real-{uuid.uuid4()}",
        event_type="ASSEMBLY_FAILED",
        severity="ERROR",
        title="Episode preview failed",
        body="preview failed",
        target_json={"episode_id": str(ep_real)},
        channels_json=["discord"],
        delivery_json={"discord": "PENDING"},
        episode_id=ep_real,
        clip_id=None,
    )
    assert nc.is_test_run(real_ev) is False


def test_enqueue_stamps_test_run_permanently_and_survives_flag_removal(
    tmp_path: Path, monkeypatch
) -> None:
    flag = tmp_path / "test_run.flag"
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
    monkeypatch.delenv("H3_TEST_RUN", raising=False)

    settings = _settings(tmp_path)
    engine = create_database_engine(settings)
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        proj = Project(slug="p-guard", name="Guard Test", settings_json={})
        ep_flagged = Episode(project=proj, episode_number=1, title="Flagged Ep", target_runtime_sec=60, settings_json={})
        ep_setting = Episode(
            project=proj,
            episode_number=2,
            title="Settings Test Ep",
            target_runtime_sec=60,
            settings_json={"test_run": True},
        )
        ep_archived = Episode(
            project=proj,
            episode_number=3,
            title="Archived Ep",
            target_runtime_sec=60,
            archived_at=datetime.now(UTC).replace(tzinfo=None),
        )
        ep_prod = Episode(project=proj, episode_number=4, title="Prod Ep", target_runtime_sec=60, settings_json={})
        session.add_all([proj, ep_flagged, ep_setting, ep_archived, ep_prod])
        session.commit()

        flag.write_text(json.dumps({"until_epoch": time.time() + 600, "clip_ids": [str(uuid.uuid4())], "episode_ids": [str(ep_flagged.id)]}))
        ev_flag = enqueue_notification(
            session,
            event_key="qc-complete-flagged",
            event_type="QC_COMPLETE",
            title="Automatic QC PASS",
            body="done",
            target={"episode_id": str(ep_flagged.id)},
            episode_id=ep_flagged.id,
        )
        flag.unlink()  # Flag expired/removed BEFORE dispatcher runs!

        ev_setting = enqueue_notification(
            session,
            event_key="assembly-setting",
            event_type="ASSEMBLY_FAILED",
            title="Episode preview failed",
            body="failed",
            target={"episode_id": str(ep_setting.id)},
        )
        ev_arch = enqueue_notification(
            session,
            event_key="qc-complete-archived",
            event_type="QC_COMPLETE",
            title="Automatic QC FAIL",
            body="archived",
            episode_id=ep_archived.id,
        )
        ev_prod = enqueue_notification(
            session,
            event_key="assembly-prod",
            event_type="ASSEMBLY_COMPLETE",
            title="Episode preview ready",
            body="ready",
            target={"episode_id": str(ep_prod.id)},
            episode_id=ep_prod.id,
        )
        session.commit()

        assert ev_flag.target_json.get("test_run") is True
        assert ev_setting.target_json.get("test_run") is True
        assert ev_setting.episode_id == ep_setting.id
        assert ev_arch.target_json.get("test_run") is True
        assert ev_prod.target_json.get("test_run") is not True

        async def boom(*_args, **_kwargs):
            raise AssertionError("Discord must never be called for test-run events")

        monkeypatch.setattr(nc, "build_discord_message", boom)
        for test_ev in (ev_flag, ev_setting, ev_arch):
            assert asyncio.run(nc.send_discord(test_ev, settings)) is None
        assert nc.is_test_run(ev_prod) is False


def test_assembly_preview_route_populates_episode_and_suppresses_test_discord(
    tmp_path: Path, monkeypatch
) -> None:
    flag = tmp_path / "test_run.flag"
    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
    monkeypatch.setenv("H3_STUDIO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("H3_STUDIO_DATABASE_FILENAME", "route_guard.db")
    get_settings.cache_clear()
    try:
        settings = AppSettings(
            environment="test",
            project_root=tmp_path,
            database_filename="route_guard.db",
            discord_enabled=True,
            discord_bot_token="fake-token",
            discord_channel_id="1234567890",
            telegram_enabled=False,
            mobile_notifications_enabled=False,
            notification_action_secret="s" * 32,
        )
        engine = create_database_engine(settings)
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            proj = Project(slug="p-asm", name="Asm Guard", settings_json={})
            ep = Episode(
                project=proj,
                episode_number=128,
                title="Test Preview Leak Guard",
                target_runtime_sec=60,
                settings_json={"test_run": True},
            )
            session.add_all([proj, ep])
            session.commit()
            ep_id = ep.id
            proj_id = proj.id

        flag.write_text(json.dumps({"until_epoch": time.time() + 600, "episode_ids": [str(ep_id)]}))

        def fake_run_assembly(_session, episode_arg, _settings_arg, kind_arg):
            run = AssemblyRun(
                id=uuid.uuid4(),
                episode_id=episode_arg.id,
                kind=kind_arg,
                status="FAILED",
                source_snapshot_json={},
                qc_report_json={"summary": "failed"},
                output_path=None,
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
            return run

        monkeypatch.setattr(assembly_route, "run_assembly", fake_run_assembly)

        async def no_rec(_app):
            return RecoverySummary(scanned=0, reconciled=0, unresolved=0, interrupted=0, failed=0, items=())

        app = create_app(settings, startup_recovery=no_rec)
        with TestClient(app) as client:
            resp = client.post(f"/api/v1/review/episodes/{ep_id}/assembly/preview", json={})
            assert resp.status_code == 201, resp.text

        with Session(engine) as session:
            ev = session.query(NotificationEvent).filter_by(event_type="ASSEMBLY_FAILED").one()
            assert ev.episode_id == ep_id
            assert ev.project_id == proj_id
            assert ev.target_json.get("test_run") is True

            async def boom(*_a, **_k):
                raise AssertionError("Discord must be skipped for preview failure of test episode")

            monkeypatch.setattr(nc, "build_discord_message", boom)
            assert asyncio.run(nc.send_discord(ev, settings)) is None
    finally:
        get_settings.cache_clear()
