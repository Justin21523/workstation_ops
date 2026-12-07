"""Add Episode.active_production_command_id/_kind for single-flight ownership."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "e4f5g6h7i8j9"
down_revision: str | None = "d3e4f5g6h7i8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("episodes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("active_production_command_id", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("active_production_command_kind", sa.String(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("episodes", schema=None) as batch_op:
        batch_op.drop_column("active_production_command_kind")
        batch_op.drop_column("active_production_command_id")
