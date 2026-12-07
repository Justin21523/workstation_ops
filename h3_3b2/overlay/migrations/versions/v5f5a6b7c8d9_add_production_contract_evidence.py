"""Persist the immutable F5 production contract on Candidates."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "v5f5a6b7c8d9"
down_revision: str | None = "u4t5b6c7d8e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "candidates",
        sa.Column("production_contract_snapshot_json", sa.JSON(), nullable=True),
    )
    op.add_column(
        "candidates",
        sa.Column("production_contract_hash", sa.String(length=128), nullable=True),
    )
    op.create_index(
        "ix_candidates_production_contract_hash",
        "candidates",
        ["production_contract_hash"],
    )


def downgrade() -> None:
    op.drop_index("ix_candidates_production_contract_hash", table_name="candidates")
    op.drop_column("candidates", "production_contract_hash")
    op.drop_column("candidates", "production_contract_snapshot_json")
