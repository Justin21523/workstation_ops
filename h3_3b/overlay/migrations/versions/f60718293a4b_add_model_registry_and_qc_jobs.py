"""add local model registry and durable QC jobs"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "f60718293a4b"
down_revision: str | None = "e5f60718293a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_artifacts",
        sa.Column("canonical_path", sa.Text(), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("capabilities_json", sa.JSON(), nullable=False),
        sa.Column("revision", sa.String(length=160), nullable=False),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("verification_error", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("last_verified_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canonical_path", "revision", name="model_artifact_path_revision_unique"),
    )
    op.create_index("ix_model_artifacts_category", "model_artifacts", ["category"])
    op.create_index("ix_model_artifacts_status", "model_artifacts", ["status"])

    op.create_table(
        "qc_jobs",
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("input_checksum", sa.String(length=128), nullable=True),
        sa.Column("requested_adapters_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("retry_after", sa.DateTime(), nullable=True),
        sa.Column("worker_id", sa.String(length=160), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=240), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="qc_job_idempotency_unique"),
    )
    op.create_index("ix_qc_jobs_candidate_id", "qc_jobs", ["candidate_id"])
    op.create_index("ix_qc_jobs_status", "qc_jobs", ["status"])

    op.create_table(
        "qc_job_events",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("adapter_id", sa.String(length=80), nullable=False),
        sa.Column("adapter_version", sa.String(length=80), nullable=False),
        sa.Column("model_artifact_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("metrics_json", sa.JSON(), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.ForeignKeyConstraint(["job_id"], ["qc_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_artifact_id"], ["model_artifacts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qc_job_events_job_id", "qc_job_events", ["job_id"])
    op.create_index("ix_qc_job_events_model_artifact_id", "qc_job_events", ["model_artifact_id"])

    op.create_table(
        "qc_worker_heartbeats",
        sa.Column("worker_id", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=True),
        sa.Column("device", sa.String(length=80), nullable=True),
        sa.Column("detail_json", sa.JSON(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False, server_default=sa.text("(CURRENT_TIMESTAMP)")),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("worker_id", name="qc_worker_id_unique"),
    )


def downgrade() -> None:
    op.drop_table("qc_worker_heartbeats")
    op.drop_index("ix_qc_job_events_model_artifact_id", table_name="qc_job_events")
    op.drop_index("ix_qc_job_events_job_id", table_name="qc_job_events")
    op.drop_table("qc_job_events")
    op.drop_index("ix_qc_jobs_status", table_name="qc_jobs")
    op.drop_index("ix_qc_jobs_candidate_id", table_name="qc_jobs")
    op.drop_table("qc_jobs")
    op.drop_index("ix_model_artifacts_status", table_name="model_artifacts")
    op.drop_index("ix_model_artifacts_category", table_name="model_artifacts")
    op.drop_table("model_artifacts")
