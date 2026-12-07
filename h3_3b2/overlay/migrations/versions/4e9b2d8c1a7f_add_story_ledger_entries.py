"""add immutable approved story ledger entries

Revision ID: 4e9b2d8c1a7f
Revises: dbccdb712c52
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "4e9b2d8c1a7f"
down_revision: str | None = "dbccdb712c52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "story_ledger_entries",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("clip_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), nullable=False),
        sa.Column("clip_index", sa.Integer(), nullable=False),
        sa.Column("actual_ending_state_json", sa.JSON(), nullable=False),
        sa.Column("first_speaker", sa.String(length=160), nullable=True),
        sa.Column("last_speaker", sa.String(length=160), nullable=True),
        sa.Column("context_json", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.CheckConstraint("clip_index >= 1", name=op.f("ck_story_ledger_entries_ledger_clip_index_positive")),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["clip_id"], ["clips.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["candidate_id"], ["candidates.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "clip_id", name="ledger_clip_per_episode"),
        sa.UniqueConstraint("episode_id", "clip_index", name="ledger_index_per_episode"),
    )
    op.create_index(op.f("ix_story_ledger_entries_episode_id"), "story_ledger_entries", ["episode_id"])
    op.create_index(op.f("ix_story_ledger_entries_clip_id"), "story_ledger_entries", ["clip_id"])
    op.create_index(op.f("ix_story_ledger_entries_candidate_id"), "story_ledger_entries", ["candidate_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_story_ledger_entries_candidate_id"), table_name="story_ledger_entries")
    op.drop_index(op.f("ix_story_ledger_entries_clip_id"), table_name="story_ledger_entries")
    op.drop_index(op.f("ix_story_ledger_entries_episode_id"), table_name="story_ledger_entries")
    op.drop_table("story_ledger_entries")
