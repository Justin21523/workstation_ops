"""persist planned Clip source snapshot for stale detection"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "b3c4d5e6f718"
down_revision: str | None = "b2c3d4e5f607"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("planning_snapshot_json", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("planning_fingerprint", sa.String(length=128), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("planning_fingerprint")
        batch.drop_column("planning_snapshot_json")
