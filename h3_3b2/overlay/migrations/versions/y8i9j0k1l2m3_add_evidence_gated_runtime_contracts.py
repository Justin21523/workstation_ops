"""Add M1 evidence, immutable Beat schedules, and runtime allocation snapshots."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "y8i9j0k1l2m3"
down_revision: str | None = "x7g8h9i0j1k2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("candidates", sa.Column("execution_snapshot_json", sa.JSON(), nullable=True))
    op.create_table(
        "beat_execution_schedules",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("beat_id", sa.Uuid(), nullable=False),
        sa.Column("schedule_version", sa.String(128), nullable=False),
        sa.Column("geometry_version", sa.String(128), nullable=True),
        sa.Column("allocation_version", sa.String(128), nullable=True),
        sa.Column("schedule_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["beat_id"], ["beats.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("beat_id", "schedule_version", name="beat_schedule_version_unique"),
    )
    op.create_index("ix_beat_execution_schedules_episode_id", "beat_execution_schedules", ["episode_id"])
    op.create_index("ix_beat_execution_schedules_beat_id", "beat_execution_schedules", ["beat_id"])
    op.create_table(
        "episode_runtime_allocations",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("allocation_version", sa.String(128), nullable=False),
        sa.Column("geometry_version", sa.String(128), nullable=False),
        sa.Column("target_runtime_sec", sa.Float(), nullable=False),
        sa.Column("accepted_effective_runtime_sec", sa.Float(), nullable=False),
        sa.Column("remaining_runtime_sec", sa.Float(), nullable=False),
        sa.Column("estimated_total_clip_count", sa.Integer(), nullable=False),
        sa.Column("remaining_clip_count", sa.Integer(), nullable=False),
        sa.Column("predicted_final_runtime_sec", sa.Float(), nullable=False),
        sa.Column("delta_from_target_sec", sa.Float(), nullable=False),
        sa.Column("runtime_tolerance_sec", sa.Float(), nullable=False),
        sa.Column("allocation_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "allocation_version", name="episode_runtime_allocation_version"),
    )
    op.create_index("ix_episode_runtime_allocations_episode_id", "episode_runtime_allocations", ["episode_id"])
    op.create_table(
        "candidate_review_evidence",
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("evidence_hash", sa.String(128), nullable=False),
        sa.Column("idempotency_key", sa.String(240), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id", "revision", name="candidate_review_evidence_revision"),
        sa.UniqueConstraint("idempotency_key", name="candidate_review_evidence_idempotency"),
    )
    op.create_index("ix_candidate_review_evidence_candidate_id", "candidate_review_evidence", ["candidate_id"])


def downgrade() -> None:
    op.drop_index("ix_candidate_review_evidence_candidate_id", table_name="candidate_review_evidence")
    op.drop_table("candidate_review_evidence")
    op.drop_index("ix_episode_runtime_allocations_episode_id", table_name="episode_runtime_allocations")
    op.drop_table("episode_runtime_allocations")
    op.drop_index("ix_beat_execution_schedules_beat_id", table_name="beat_execution_schedules")
    op.drop_index("ix_beat_execution_schedules_episode_id", table_name="beat_execution_schedules")
    op.drop_table("beat_execution_schedules")
    op.drop_column("candidates", "execution_snapshot_json")
