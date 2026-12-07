"""add application settings

Revision ID: 9b7c1d2e3f40
Revises: 878c6f0e5150
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "9b7c1d2e3f40"
down_revision: str | None = "878c6f0e5150"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "application_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("scope_key", sa.String(length=40), nullable=False),
        sa.Column("settings_json", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key"),
    )


def downgrade() -> None:
    op.drop_table("application_settings")
