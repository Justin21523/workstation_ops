"""Add safe archive state to reference identity records.

Revision ID: a1b2c3d4e5f6
Revises: 9b7c1d2e3f40
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "a2b3c4d5e6f7"
down_revision: str | None = "9b7c1d2e3f40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("reference_entities", "reference_subjects", "reference_speakers"):
        op.add_column(table, sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table in ("reference_speakers", "reference_subjects", "reference_entities"):
        op.drop_column(table, "archived_at")
