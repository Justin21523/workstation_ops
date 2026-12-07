"""Add scoped durable production and notification state."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "u4t5b6c7d8e9"
down_revision: str | None = "t394a6b7c8d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # These columns are nullable for receipts created by pre-R4T builds. New
    # domain commands/events always populate the complete scope.
    op.add_column("production_commands", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.add_column("production_commands", sa.Column("target_snapshot_json", sa.JSON(), nullable=True))
    op.add_column("production_commands", sa.Column("parent_command_id", sa.Uuid(), nullable=True))
    op.add_column("production_commands", sa.Column("pipeline_run_id", sa.Uuid(), nullable=True))
    op.add_column("production_commands", sa.Column("current_stage", sa.String(80), nullable=True))
    op.add_column("production_commands", sa.Column("retryable", sa.Boolean(), nullable=True))
    op.add_column("production_commands", sa.Column("claimed_at", sa.DateTime(), nullable=True))
    op.execute("UPDATE production_commands SET target_snapshot_json = '{}' WHERE target_snapshot_json IS NULL")
    op.execute("UPDATE production_commands SET retryable = 1 WHERE retryable IS NULL")
    op.create_index("ix_production_commands_project_id", "production_commands", ["project_id"])

    for name, column in (
        ("project_id", sa.Uuid()),
        ("episode_id", sa.Uuid()),
        ("clip_id", sa.Uuid()),
        ("candidate_id", sa.Uuid()),
        ("state_revision", sa.Integer()),
    ):
        op.add_column("notification_events", sa.Column(name, column, nullable=True))
    op.create_index("ix_notification_events_candidate_id", "notification_events", ["candidate_id"])

    op.add_column("notification_deliveries", sa.Column("payload_hash", sa.String(128), nullable=True))
    op.add_column("notification_deliveries", sa.Column("claimed_at", sa.DateTime(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("next_attempt_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("notification_deliveries", "next_attempt_at")
    op.drop_column("notification_deliveries", "claimed_at")
    op.drop_column("notification_deliveries", "payload_hash")
    op.drop_index("ix_notification_events_candidate_id", table_name="notification_events")
    for name in ("state_revision", "candidate_id", "clip_id", "episode_id", "project_id"):
        op.drop_column("notification_events", name)
    op.drop_index("ix_production_commands_project_id", table_name="production_commands")
    for name in ("claimed_at", "retryable", "current_stage", "pipeline_run_id", "parent_command_id", "target_snapshot_json", "project_id"):
        op.drop_column("production_commands", name)
