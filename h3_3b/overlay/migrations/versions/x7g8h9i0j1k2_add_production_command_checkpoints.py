"""Add durable planner checkpoints and command-key Candidate idempotency.

Revision ID: x7g8h9i0j1k2
Revises: w6f6a7b8c9d0
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "x7g8h9i0j1k2"
down_revision: str | None = "w6f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "production_commands",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("production_commands", sa.Column("last_successful_stage", sa.String(80)))
    op.add_column(
        "production_commands",
        sa.Column("checkpoint_json", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "production_commands",
        sa.Column("failure_evidence_json", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column("production_commands", sa.Column("retry_strategy", sa.String(40)))
    op.add_column("production_commands", sa.Column("last_transition_at", sa.DateTime()))
    op.add_column("candidates", sa.Column("production_command_key", sa.String(240)))
    op.create_index(
        "ix_candidates_production_command_key",
        "candidates",
        ["production_command_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_candidates_production_command_key", table_name="candidates")
    op.drop_column("candidates", "production_command_key")
    for column in (
        "last_transition_at",
        "retry_strategy",
        "failure_evidence_json",
        "checkpoint_json",
        "last_successful_stage",
        "attempt_count",
    ):
        op.drop_column("production_commands", column)
