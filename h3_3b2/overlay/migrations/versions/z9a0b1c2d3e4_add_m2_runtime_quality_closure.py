"""Add M2 runtime quality, dialogue continuation and stage evidence."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "z9a0b1c2d3e4"
down_revision: str | None = "y8i9j0k1l2m3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "candidates",
        sa.Column("telemetry_json", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "production_commands",
        sa.Column("scope_snapshot_json", sa.JSON(), nullable=False, server_default="{}"),
    )

    op.create_table(
        "dialogue_continuation_plans",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("beat_id", sa.Uuid(), nullable=False),
        sa.Column("dramatic_unit_id", sa.String(240), nullable=False),
        sa.Column("continuation_id", sa.String(160), nullable=False),
        sa.Column("source_dialogue_sha256", sa.String(64), nullable=False),
        sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("current_segment_index", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["beat_id"], ["beats.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("continuation_id", name="dialogue_continuation_id_unique"),
    )
    for column in ("project_id", "episode_id", "beat_id"):
        op.create_index(f"ix_dialogue_continuation_plans_{column}", "dialogue_continuation_plans", [column])

    op.create_table(
        "dialogue_continuation_segments",
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("continuation_id", sa.String(160), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("beat_id", sa.Uuid(), nullable=False),
        sa.Column("clip_id", sa.Uuid(), nullable=True),
        sa.Column("approved_candidate_id", sa.Uuid(), nullable=True),
        sa.Column("previous_canonical_candidate_id", sa.Uuid(), nullable=True),
        sa.Column("segment_index", sa.Integer(), nullable=False),
        sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("speaker_sequence_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("dialogue_text", sa.Text(), nullable=False),
        sa.Column("dialogue_sha256", sa.String(64), nullable=False),
        sa.Column("planned_silent_head_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("planned_silent_tail_sec", sa.Float(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False, server_default="PLANNED"),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["plan_id"], ["dialogue_continuation_plans.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["beat_id"], ["beats.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_candidate_id"], ["candidates.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["previous_canonical_candidate_id"], ["candidates.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", "segment_index", name="dialogue_segment_ordinal_unique"),
    )
    for column in ("plan_id", "continuation_id", "project_id", "episode_id", "beat_id", "clip_id"):
        op.create_index(f"ix_dialogue_continuation_segments_{column}", "dialogue_continuation_segments", [column])

    op.create_table(
        "candidate_quality_reports",
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("overall_status", sa.String(24), nullable=False),
        sa.Column("components_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("report_hash", sa.String(64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id", "revision", name="candidate_quality_revision_unique"),
    )
    op.create_index("ix_candidate_quality_reports_candidate_id", "candidate_quality_reports", ["candidate_id"])

    op.create_table(
        "production_command_stage_events",
        sa.Column("command_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(80), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("error_code", sa.String(160), nullable=True),
        sa.Column("safe_diagnostic", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(240), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["command_id"], ["production_commands.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("command_id", "sequence", name="production_stage_sequence_unique"),
    )
    op.create_index("ix_production_command_stage_events_command_id", "production_command_stage_events", ["command_id"])


def downgrade() -> None:
    op.drop_index("ix_production_command_stage_events_command_id", table_name="production_command_stage_events")
    op.drop_table("production_command_stage_events")
    op.drop_index("ix_candidate_quality_reports_candidate_id", table_name="candidate_quality_reports")
    op.drop_table("candidate_quality_reports")
    for column in ("plan_id", "continuation_id", "project_id", "episode_id", "beat_id", "clip_id"):
        op.drop_index(f"ix_dialogue_continuation_segments_{column}", table_name="dialogue_continuation_segments")
    op.drop_table("dialogue_continuation_segments")
    for column in ("project_id", "episode_id", "beat_id"):
        op.drop_index(f"ix_dialogue_continuation_plans_{column}", table_name="dialogue_continuation_plans")
    op.drop_table("dialogue_continuation_plans")
    op.drop_column("production_commands", "scope_snapshot_json")
    op.drop_column("candidates", "telemetry_json")
