"""add durable story structure authoring revisions and archival state"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "b2c3d4e5f607"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("acts", "scenes", "beats"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("archived_at", sa.DateTime(), nullable=True))
            batch.add_column(sa.Column("archived_by", sa.String(length=160), nullable=True))

    op.create_table(
        "story_structure_revisions",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=160), nullable=False),
        sa.Column("source", sa.String(length=60), nullable=False),
        sa.Column("change_type", sa.String(length=80), nullable=False),
        sa.Column("affected_ids_json", sa.JSON(), nullable=False),
        sa.Column("before_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("after_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=240), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("revision_number >= 1", name="structure_revision_positive"),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "episode_id", "idempotency_key", name="structure_revision_idempotency_per_episode"
        ),
        sa.UniqueConstraint(
            "episode_id", "revision_number", name="structure_revision_number_per_episode"
        ),
    )
    op.create_index(
        op.f("ix_story_structure_revisions_episode_id"),
        "story_structure_revisions",
        ["episode_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_story_structure_revisions_episode_id"),
        table_name="story_structure_revisions",
    )
    op.drop_table("story_structure_revisions")
    for table in ("beats", "scenes", "acts"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("archived_by")
            batch.drop_column("archived_at")
