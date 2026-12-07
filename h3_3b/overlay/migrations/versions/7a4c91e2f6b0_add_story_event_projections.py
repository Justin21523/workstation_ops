"""add story event sourcing and projection tables

Revision ID: 7a4c91e2f6b0
Revises: 4e9b2d8c1a7f
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "7a4c91e2f6b0"
down_revision: str | None = "4e9b2d8c1a7f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "story_events",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column(
            "event_type",
            sa.Enum(
                "BIBLE_UPDATED", "HIERARCHY_REVISION_CONFIRMED",
                "HIERARCHY_REVISION_REJECTED", "MEMORY_PROPOSED",
                "MEMORY_CONFIRMED", "MEMORY_REJECTED", "CANDIDATE_RENDERED",
                "CANDIDATE_REJECTED", "CANDIDATE_APPROVED",
                "CANONICAL_STATE_UPDATED", "PACING_EVALUATED", "MANUAL_OVERRIDE",
                name="story_event_type", native_enum=False, create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("aggregate_type", sa.String(length=120), nullable=False),
        sa.Column("aggregate_id", sa.String(length=160), nullable=False),
        sa.Column(
            "actor_type",
            sa.Enum("HUMAN", "LLM", "SYSTEM", name="story_actor_type", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column("actor_id", sa.String(length=160), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("correlation_id", sa.String(length=160), nullable=True),
        sa.Column("idempotency_key", sa.String(length=240), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("previous_hash", sa.String(length=128), nullable=True),
        sa.Column("event_hash", sa.String(length=128), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.CheckConstraint("sequence_number >= 1", name=op.f("ck_story_events_story_event_sequence_positive")),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "sequence_number", name="story_event_sequence_per_episode"),
        sa.UniqueConstraint("episode_id", "idempotency_key", name="story_event_idempotency_per_episode"),
    )
    op.create_index(op.f("ix_story_events_episode_id"), "story_events", ["episode_id"])

    op.create_table(
        "story_projections",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("last_event_sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bible_json", sa.JSON(), nullable=False),
        sa.Column("memory_json", sa.JSON(), nullable=False),
        sa.Column("clock_json", sa.JSON(), nullable=False),
        sa.Column("pacing_json", sa.JSON(), nullable=False),
        sa.Column("projection_hash", sa.String(length=128), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", name="story_projection_episode_unique"),
    )
    op.create_index(op.f("ix_story_projections_episode_id"), "story_projections", ["episode_id"])

    op.create_table(
        "story_memory_revisions",
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PROPOSED", "CONFIRMED", "REJECTED",
                name="story_memory_revision_status", native_enum=False, create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("source_model", sa.String(length=200), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=False),
        sa.ForeignKeyConstraint(["episode_id"], ["episodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("episode_id", "revision_number", name="memory_revision_number_per_episode"),
    )
    op.create_index(op.f("ix_story_memory_revisions_episode_id"), "story_memory_revisions", ["episode_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_story_memory_revisions_episode_id"), table_name="story_memory_revisions")
    op.drop_table("story_memory_revisions")
    op.drop_index(op.f("ix_story_projections_episode_id"), table_name="story_projections")
    op.drop_table("story_projections")
    op.drop_index(op.f("ix_story_events_episode_id"), table_name="story_events")
    op.drop_table("story_events")
