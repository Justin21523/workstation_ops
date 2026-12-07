"""LF2-R4T-F14-B3-1 -- the single authorized migration (adding
StoryEventType.MEMORY_DELTA_CONFIRMED to the story_events CHECK constraint).

Runs the REAL Alembic upgrade path (the full migration history, not
Base.metadata.create_all -- the ordinary test session fixture uses
create_all, which builds the CHECK constraint fresh from the current model
and would never actually exercise the incremental ALTER-constraint path)
against a disposable, real-file scratch SQLite database. Never touches the
real dev-project database.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from h3_studio.core.config import get_settings

BACKEND_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def scratch_alembic_db():
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "scratch_f14b3_1.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        previous_env = os.environ.get("H3_STUDIO_DATABASE_URL")
        os.environ["H3_STUDIO_DATABASE_URL"] = db_url
        get_settings.cache_clear()
        try:
            cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
            yield cfg, db_url
        finally:
            if previous_env is None:
                os.environ.pop("H3_STUDIO_DATABASE_URL", None)
            else:
                os.environ["H3_STUDIO_DATABASE_URL"] = previous_env
            get_settings.cache_clear()


_PROJECT_ID = "11111111111111111111111111111111"
_EPISODE_ID = "22222222222222222222222222222222"
_next_sequence = iter(range(1, 1000))


def _ensure_project_and_episode(conn) -> None:
    exists = conn.execute(
        text("SELECT 1 FROM episodes WHERE id = :id"), {"id": _EPISODE_ID}
    ).fetchone()
    if exists:
        return
    # Raw SQL (not the ORM) deliberately: this test targets the DB-level
    # CHECK constraint directly, including the case that must still reject
    # an unknown event_type -- an ORM insert would fail Python-side enum
    # validation before ever reaching SQLite, which is not what this test
    # is verifying. Every NOT NULL column without a real server_default is
    # supplied explicitly (Python-side `default=` on the model does not
    # apply to a raw INSERT).
    conn.execute(text(
        "INSERT INTO projects (id, name, slug, settings_json, created_at, updated_at) "
        "VALUES (:id, 'p', 'p-slug', '{}', datetime('now'), datetime('now'))"
    ), {"id": _PROJECT_ID})
    conn.execute(text(
        "INSERT INTO episodes (id, project_id, episode_number, title, target_runtime_sec, "
        "bible_json, settings_json, canonical_story_state_json, production_status, "
        "created_at, updated_at) "
        "VALUES (:id, :project_id, 1, 'e', 60, '{}', '{}', '{}', 'IDLE', "
        "datetime('now'), datetime('now'))"
    ), {"id": _EPISODE_ID, "project_id": _PROJECT_ID})


def _insert_story_event_row(db_url: str, *, event_type: str) -> None:
    engine = create_engine(db_url)
    with engine.begin() as conn:
        _ensure_project_and_episode(conn)
        sequence = next(_next_sequence)
        conn.execute(text(
            "INSERT INTO story_events (id, episode_id, sequence_number, event_type, aggregate_type, "
            "aggregate_id, actor_type, payload_json, schema_version, event_hash, created_at) "
            "VALUES (lower(hex(randomblob(16))), :episode_id, :sequence, :event_type, "
            "'EPISODE', 'e', 'SYSTEM', '{}', 1, 'x', datetime('now'))"
        ), {"episode_id": _EPISODE_ID, "sequence": sequence, "event_type": event_type})
    engine.dispose()


def test_upgrade_head_accepts_memory_delta_confirmed(scratch_alembic_db) -> None:
    cfg, db_url = scratch_alembic_db
    command.upgrade(cfg, "head")
    # Full real migration history applied cleanly -- MEMORY_DELTA_CONFIRMED
    # is now a valid event_type per the rebuilt CHECK constraint.
    _insert_story_event_row(db_url, event_type="MEMORY_DELTA_CONFIRMED")
    engine = create_engine(db_url)
    with engine.connect() as conn:
        count = conn.execute(text(
            "SELECT COUNT(*) FROM story_events WHERE event_type = 'MEMORY_DELTA_CONFIRMED'"
        )).scalar()
    engine.dispose()
    assert count == 1


def test_upgrade_head_still_rejects_unknown_event_type(scratch_alembic_db) -> None:
    cfg, db_url = scratch_alembic_db
    command.upgrade(cfg, "head")
    with pytest.raises(IntegrityError):
        _insert_story_event_row(db_url, event_type="NOT_A_REAL_EVENT_TYPE")


def test_downgrade_refuses_when_memory_delta_confirmed_rows_exist(scratch_alembic_db) -> None:
    cfg, db_url = scratch_alembic_db
    command.upgrade(cfg, "head")
    _insert_story_event_row(db_url, event_type="MEMORY_DELTA_CONFIRMED")
    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(cfg, "e4f5g6h7i8j9")  # revert the F14-B3-1 migration by name
    # The refused downgrade must not have corrupted/dropped the row.
    engine = create_engine(db_url)
    with engine.connect() as conn:
        count = conn.execute(text(
            "SELECT COUNT(*) FROM story_events WHERE event_type = 'MEMORY_DELTA_CONFIRMED'"
        )).scalar()
    engine.dispose()
    assert count == 1


def test_downgrade_succeeds_when_no_memory_delta_confirmed_rows_exist(scratch_alembic_db) -> None:
    cfg, db_url = scratch_alembic_db
    command.upgrade(cfg, "head")
    _insert_story_event_row(db_url, event_type="CANDIDATE_APPROVED")
    command.downgrade(cfg, "e4f5g6h7i8j9")  # revert the F14-B3-1 migration by name
    with pytest.raises(IntegrityError):
        _insert_story_event_row(db_url, event_type="MEMORY_DELTA_CONFIRMED")
