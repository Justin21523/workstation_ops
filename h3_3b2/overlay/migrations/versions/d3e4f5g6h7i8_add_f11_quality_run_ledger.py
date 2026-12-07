"""Add F11 production quality run ledger."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "d3e4f5g6h7i8"
down_revision: str | None = "c2d3e4f5g6h7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "production_quality_runs",
        sa.Column("run_key", sa.String(240), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(40), nullable=False),
        sa.Column("policy_profile", sa.String(40), nullable=False),
        sa.Column("policy_version", sa.String(40), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="RUNNING"),
        sa.Column("stop_reason", sa.String(160), nullable=True),
        sa.Column("max_decisions", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("max_consecutive_failures", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("metrics_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_key", name="production_quality_run_key_unique"),
    )
    op.create_index("ix_production_quality_runs_project_id", "production_quality_runs", ["project_id"])
    op.create_index("ix_production_quality_runs_episode_id", "production_quality_runs", ["episode_id"])

    op.create_table(
        "production_quality_decisions",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("decision_key", sa.String(240), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("clip_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_status_before", sa.String(40), nullable=False),
        sa.Column("decision", sa.String(40), nullable=False),
        sa.Column("policy_profile", sa.String(40), nullable=False),
        sa.Column("overall_status", sa.String(24), nullable=False),
        sa.Column("reason_codes_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("retry_action", sa.String(40), nullable=True),
        sa.Column("review_command_id", sa.Uuid(), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["run_id"], ["production_quality_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["review_command_id"], ["production_commands.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "sequence", name="production_quality_decision_sequence_unique"),
        sa.UniqueConstraint("candidate_id", "decision_key", name="production_quality_candidate_decision_unique"),
    )
    for column in ("run_id", "project_id", "episode_id", "clip_id", "candidate_id", "review_command_id"):
        op.create_index(
            f"ix_production_quality_decisions_{column}",
            "production_quality_decisions",
            [column],
        )


def downgrade() -> None:
    for column in ("run_id", "project_id", "episode_id", "clip_id", "candidate_id", "review_command_id"):
        op.drop_index(f"ix_production_quality_decisions_{column}", table_name="production_quality_decisions")
    op.drop_table("production_quality_decisions")
    op.drop_index("ix_production_quality_runs_episode_id", table_name="production_quality_runs")
    op.drop_index("ix_production_quality_runs_project_id", table_name="production_quality_runs")
    op.drop_table("production_quality_runs")
