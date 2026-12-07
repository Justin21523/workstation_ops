"""F8: add Candidate artifact-set, canonical-safety and audio-policy columns."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "c2d3e4f5g6h7"
down_revision: str | None = "b1c2d3e4f5g6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("candidates", sa.Column("artifact_set_json", sa.JSON(), nullable=True))
    op.add_column("candidates", sa.Column("canonical_safety_status", sa.String(length=64), nullable=True))
    op.add_column(
        "candidates",
        sa.Column(
            "audio_output_policy",
            sa.String(length=64),
            nullable=False,
            server_default="H3_NATIVE_SPEECH",
        ),
    )


def downgrade() -> None:
    op.drop_column("candidates", "audio_output_policy")
    op.drop_column("candidates", "canonical_safety_status")
    op.drop_column("candidates", "artifact_set_json")
