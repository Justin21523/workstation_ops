"""Persist runtime allocation evidence for dialogue continuation plans."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "a0b1c2d3e4f5"
down_revision: str | None = "z9a0b1c2d3e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "dialogue_continuation_plans",
        sa.Column("allocation_json", sa.JSON(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("dialogue_continuation_plans", "allocation_json")
