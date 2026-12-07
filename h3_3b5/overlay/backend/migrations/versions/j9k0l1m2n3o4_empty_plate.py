"""Add empty_plate_reference_id to prompt_scenes for FL2VA I2V empty-scene generation.

Additive only. Downgrade drops the single nullable column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "j9k0l1m2n3o4"
down_revision: str | None = "i8j9k0l1m2n3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("prompt_scenes", sa.Column("empty_plate_reference_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("prompt_scenes") as batch:
        batch.drop_column("empty_plate_reference_id")
