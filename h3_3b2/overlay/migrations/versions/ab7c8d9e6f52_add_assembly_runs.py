"""add immutable episode assembly runs"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "ab7c8d9e6f52"
down_revision: str | None = "9a6b7c8d5e41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "assembly_runs",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("run_key", sa.String(length=240), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("source_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("qc_report_json", sa.JSON(), nullable=False),
        sa.Column("output_path", sa.Text(), nullable=True),
        sa.Column("output_sha256", sa.String(length=128), nullable=True),
        sa.Column("output_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("output_duration_sec", sa.Float(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "run_key", name="assembly_run_key_unique"),
    )
    op.create_index("ix_assembly_runs_episode_id", "assembly_runs", ["episode_id"])


def downgrade() -> None:
    op.drop_index("ix_assembly_runs_episode_id", table_name="assembly_runs")
    op.drop_table("assembly_runs")
