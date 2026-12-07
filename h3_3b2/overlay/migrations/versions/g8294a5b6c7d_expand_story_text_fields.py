"""allow unrestricted narrative text in story structure"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "g8294a5b6c7d"
down_revision: str | None = "f718293a4b5c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns_by_table = {
        "acts": {"title": sa.String(length=240)},
        "scenes": {
            "title": sa.String(length=240), "location": sa.String(length=300),
            "camera_profile": sa.String(length=120), "dialogue_density": sa.String(length=60),
            "entry_transition": sa.String(length=120), "exit_transition": sa.String(length=120),
        },
        "beats": {"title": sa.String(length=240)},
    }
    for table, columns in columns_by_table.items():
        with op.batch_alter_table(table) as batch:
            for column, existing_type in columns.items():
                batch.alter_column(column, existing_type=existing_type, type_=sa.Text())


def downgrade() -> None:
    for table, columns in {
        "acts": ("title",),
        "scenes": (
            "title", "location", "camera_profile", "dialogue_density",
            "entry_transition", "exit_transition",
        ),
        "beats": ("title",),
    }.items():
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.alter_column(column, existing_type=sa.Text(), type_=sa.String(length=240))
