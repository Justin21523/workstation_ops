"""Add stable Beat event and authored dialogue execution records."""

from collections.abc import Sequence
import json
import uuid

from alembic import op
import sqlalchemy as sa


revision: str = "w6f6a7b8c9d0"
down_revision: str | None = "v5f5a6b7c8d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "beat_events",
        sa.Column("beat_id", sa.Uuid(), nullable=False),
        sa.Column("event_key", sa.String(160), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("authored_source", sa.String(80), nullable=False, server_default="STORY_AUTHORITY"),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["beat_id"], ["beats.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("beat_id", "event_key", name="beat_event_key_unique"),
        sa.UniqueConstraint("beat_id", "sequence_number", name="beat_event_sequence_unique"),
    )
    op.create_index("ix_beat_events_beat_id", "beat_events", ["beat_id"])
    # Add stable IDs for legacy JSON events without rewriting the authored
    # JSON column. This is an additive, deterministic read-model backfill.
    bind = op.get_bind()
    beats = bind.execute(sa.text("SELECT id, required_events_json FROM beats")).fetchall()
    for beat_id, raw_events in beats:
        try:
            events = json.loads(raw_events) if isinstance(raw_events, str) else raw_events
        except (TypeError, ValueError):
            events = []
        if not isinstance(events, list):
            continue
        for sequence, value in enumerate(events, 1):
            if isinstance(value, dict):
                event_key = str(value.get("event_id") or value.get("id") or f"event-{sequence}")
                title = str(value.get("title") or value.get("description") or event_key)
                description = str(value.get("description") or title)
            else:
                event_key = f"event-{sequence}"
                title = str(value)
                description = title
            if not title.strip():
                continue
            bind.execute(
                sa.text(
                    "INSERT INTO beat_events "
                    "(beat_id, event_key, sequence_number, title, description, authored_source, is_required, is_active, id, created_at, updated_at) "
                    "VALUES (:beat_id, :event_key, :sequence, :title, :description, 'STORY_AUTHORITY', 1, 1, :id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {
                    "beat_id": beat_id,
                    "event_key": event_key,
                    "sequence": sequence,
                    "title": title,
                    "description": description,
                    "id": str(uuid.uuid4()),
                },
            )
    op.create_table(
        "dialogue_lines",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("scene_id", sa.Uuid(), nullable=True),
        sa.Column("beat_id", sa.Uuid(), nullable=True),
        sa.Column("line_key", sa.String(160), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("speaker_key", sa.String(160), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("language", sa.String(80), nullable=False, server_default="English"),
        sa.Column("delivery_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("source", sa.String(80), nullable=False, server_default="AUTHORED"),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["scene_id"], ["scenes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["beat_id"], ["beats.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "line_key", name="dialogue_line_key_per_episode"),
    )
    op.create_index("ix_dialogue_lines_episode_id", "dialogue_lines", ["episode_id"])
    op.create_index("ix_dialogue_lines_scene_id", "dialogue_lines", ["scene_id"])
    op.create_index("ix_dialogue_lines_beat_id", "dialogue_lines", ["beat_id"])


def downgrade() -> None:
    op.drop_index("ix_dialogue_lines_beat_id", table_name="dialogue_lines")
    op.drop_index("ix_dialogue_lines_scene_id", table_name="dialogue_lines")
    op.drop_index("ix_dialogue_lines_episode_id", table_name="dialogue_lines")
    op.drop_table("dialogue_lines")
    op.drop_index("ix_beat_events_beat_id", table_name="beat_events")
    op.drop_table("beat_events")
