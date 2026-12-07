"""add durable pipeline runs and queue controls"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "e5f60718293a"
down_revision: str | None = "d4e5f6071829"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("render_jobs") as batch:
        batch.add_column(sa.Column("priority", sa.Integer(), nullable=False, server_default="100"))
        batch.add_column(sa.Column("retry_after", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("paused_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("cancelled_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("quarantined_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("quarantine_reason", sa.Text(), nullable=True))
    op.create_table(
        "pipeline_runs",
        sa.Column("episode_id", sa.Uuid(), nullable=False), sa.Column("clip_id", sa.Uuid()),
        sa.Column("candidate_id", sa.Uuid()), sa.Column("stage", sa.String(40), nullable=False),
        sa.Column("status", sa.String(40), nullable=False), sa.Column("automation_mode", sa.String(40), nullable=False),
        sa.Column("last_successful_stage", sa.String(40)), sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(160)), sa.Column("error_message", sa.Text()),
        sa.Column("actor_type", sa.String(32), nullable=False), sa.Column("actor_id", sa.String(160)),
        sa.Column("idempotency_key", sa.String(240), nullable=False), sa.Column("started_at", sa.DateTime()),
        sa.Column("completed_at", sa.DateTime()), sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("idempotency_key", name="pipeline_run_idempotency_unique"),
    )
    op.create_index("ix_pipeline_runs_episode_id", "pipeline_runs", ["episode_id"])
    op.create_index("ix_pipeline_runs_clip_id", "pipeline_runs", ["clip_id"])
    op.create_index("ix_pipeline_runs_candidate_id", "pipeline_runs", ["candidate_id"])
    op.create_table(
        "pipeline_run_events",
        sa.Column("run_id", sa.Uuid(), nullable=False), sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(60), nullable=False), sa.Column("previous_status", sa.String(40)),
        sa.Column("next_status", sa.String(40)), sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("actor_type", sa.String(32), nullable=False), sa.Column("actor_id", sa.String(160)),
        sa.Column("correlation_id", sa.String(160)), sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["pipeline_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("run_id", "sequence", name="pipeline_event_sequence_unique"),
    )
    op.create_index("ix_pipeline_run_events_run_id", "pipeline_run_events", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_pipeline_run_events_run_id", table_name="pipeline_run_events")
    op.drop_table("pipeline_run_events")
    op.drop_index("ix_pipeline_runs_candidate_id", table_name="pipeline_runs")
    op.drop_index("ix_pipeline_runs_clip_id", table_name="pipeline_runs")
    op.drop_index("ix_pipeline_runs_episode_id", table_name="pipeline_runs")
    op.drop_table("pipeline_runs")
    with op.batch_alter_table("render_jobs") as batch:
        for name in ("quarantine_reason", "quarantined_at", "cancelled_at", "paused_at", "retry_count", "retry_after", "priority"):
            batch.drop_column(name)
