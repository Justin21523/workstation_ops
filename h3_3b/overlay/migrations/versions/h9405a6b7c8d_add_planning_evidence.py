"""persist structured planning attempts for failure inspection"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "h9405a6b7c8d"
down_revision: str | None = "g8294a5b6c7d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("pipeline_runs") as batch:
        batch.add_column(
            sa.Column(
                "planning_evidence_json",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("pipeline_runs") as batch:
        batch.drop_column("planning_evidence_json")
