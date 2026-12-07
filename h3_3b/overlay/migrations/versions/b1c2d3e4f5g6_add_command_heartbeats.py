"""Add durable production-command stage heartbeat fields."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "b1c2d3e4f5g6"
down_revision: str | None = "a0b1c2d3e4f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("production_commands", sa.Column("stage_started_at", sa.DateTime(), nullable=True))
    op.add_column("production_commands", sa.Column("heartbeat_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("production_commands", "heartbeat_at")
    op.drop_column("production_commands", "stage_started_at")
