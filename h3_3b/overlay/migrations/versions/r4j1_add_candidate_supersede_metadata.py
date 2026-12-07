"""add candidate supersede metadata

Revision ID: r4j1candsup
Revises: k2738d9e0f1
"""

from alembic import op
import sqlalchemy as sa


revision = "r4j1candsup"
down_revision = "k2738d9e0f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("candidates", sa.Column("superseded_at", sa.DateTime(timezone=True)))
    op.add_column("candidates", sa.Column("superseded_reason", sa.Text()))


def downgrade() -> None:
    op.drop_column("candidates", "superseded_reason")
    op.drop_column("candidates", "superseded_at")
