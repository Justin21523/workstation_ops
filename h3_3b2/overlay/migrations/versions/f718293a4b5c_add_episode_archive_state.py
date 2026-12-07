"""add archive state to episodes"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "f718293a4b5c"
down_revision: str | None = "2289a1211c0a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("episodes") as batch:
        batch.add_column(sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("archived_by", sa.String(length=160), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("episodes") as batch:
        batch.drop_column("archived_by")
        batch.drop_column("archived_at")
