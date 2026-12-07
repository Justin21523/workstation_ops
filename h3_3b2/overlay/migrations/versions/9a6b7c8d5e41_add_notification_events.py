"""add durable notification events"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "9a6b7c8d5e41"
down_revision: str | None = "7a4c91e2f6b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notification_events",
        sa.Column("event_key", sa.String(length=240), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("target_json", sa.JSON(), nullable=False),
        sa.Column("channels_json", sa.JSON(), nullable=False),
        sa.Column("delivery_json", sa.JSON(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key", name="notification_event_key_unique"),
    )


def downgrade() -> None:
    op.drop_table("notification_events")
