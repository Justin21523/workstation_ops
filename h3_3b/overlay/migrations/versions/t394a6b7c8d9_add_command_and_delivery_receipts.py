"""Add durable production command and notification delivery receipts."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "t394a6b7c8d9"
down_revision: str | None = "s3849f0a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "production_commands",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=True),
        sa.Column("command_type", sa.String(60), nullable=False),
        sa.Column("idempotency_key", sa.String(240), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("payload_hash", sa.String(128), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(160), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="production_command_idempotency_unique"),
    )
    op.create_index("ix_production_commands_episode_id", "production_commands", ["episode_id"])
    op.create_index("ix_production_commands_candidate_id", "production_commands", ["candidate_id"])

    op.create_table(
        "notification_deliveries",
        sa.Column("notification_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("external_message_id", sa.String(240), nullable=True),
        sa.Column("external_channel_id", sa.String(240), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["notification_id"], ["notification_events.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("notification_id", "channel", name="notification_delivery_channel_unique"),
    )
    op.create_index("ix_notification_deliveries_notification_id", "notification_deliveries", ["notification_id"])

    # Backfill receipts for notifications created before this migration.
    op.execute(
        """
        INSERT INTO notification_deliveries
            (notification_id, channel, status, external_message_id, id, created_at, updated_at)
        SELECT n.id, j.value,
               CASE WHEN json_extract(n.delivery_json, '$.' || j.value) = 'SENT'
                    THEN 'SENT' ELSE 'PENDING' END,
               json_extract(n.delivery_json, '$.' || j.value || '_message_id'),
               lower(hex(randomblob(16))), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM notification_events n, json_each(n.channels_json) j
        WHERE NOT EXISTS (
            SELECT 1 FROM notification_deliveries d
            WHERE d.notification_id = n.id AND d.channel = j.value
        )
        """
    )


def downgrade() -> None:
    op.drop_index("ix_notification_deliveries_notification_id", table_name="notification_deliveries")
    op.drop_table("notification_deliveries")
    op.drop_index("ix_production_commands_candidate_id", table_name="production_commands")
    op.drop_index("ix_production_commands_episode_id", table_name="production_commands")
    op.drop_table("production_commands")
