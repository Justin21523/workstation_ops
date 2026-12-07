"""Add voice profiles, roster calibration, speech windows, turn plans, and an active flag on prompt revisions.

Additive only. Downgrade drops the four new tables and the one new column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "h7i8j9k0l1m2"
down_revision: str | None = "g6h7i8j9k0l1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _stamps() -> list[sa.Column]:
    return [sa.Column(n, sa.DateTime(), server_default=sa.func.now(), nullable=False) for n in ("created_at", "updated_at")]


def _fk(name: str, table: str, **kw) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), **kw)


def upgrade() -> None:
    op.create_table(
        "voice_profiles", sa.Column("id", sa.Uuid(), primary_key=True),
        _fk("project_id", "projects", nullable=False),
        sa.Column("character_id", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("generation_reference_id", sa.Uuid(), nullable=False),
        sa.Column("qc_centroid_path", sa.Text(), nullable=False),
        sa.Column("qc_centroid_sha256", sa.String(64), nullable=False),
        sa.Column("grade", sa.String(1), nullable=False),
        sa.Column("source_sha256_json", sa.JSON(), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("project_id", "character_id", "version", name="voice_profile_version"),
    )
    op.create_index("ix_voice_profiles_project_id", "voice_profiles", ["project_id"])
    op.create_table(
        "voice_roster_settings", _fk("project_id", "projects", primary_key=True),
        sa.Column("margin_threshold", sa.Float(), nullable=False),
        sa.Column("roster_json", sa.JSON(), nullable=False), *_stamps(),
    )
    op.create_table(
        "candidate_speech_windows", _fk("candidate_id", "candidates", primary_key=True),
        sa.Column("speech_in", sa.Float(), nullable=False), sa.Column("speech_out", sa.Float(), nullable=False),
        sa.Column("words_json", sa.JSON(), nullable=False), sa.Column("voice_profiles_json", sa.JSON(), nullable=False),
        *_stamps(),
    )
    op.create_table(
        "clip_turn_plans", _fk("clip_id", "clips", primary_key=True), _fk("episode_id", "episodes", nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("segment_index", sa.Integer(), nullable=False), sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("workflow_role", sa.String(16), nullable=False), sa.Column("speaker_key", sa.String(40)),
        sa.Column("spec_json", sa.JSON(), nullable=False), sa.Column("estimated_frames", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False), *_stamps(),
    )
    op.create_index("ix_clip_turn_plans_episode_id", "clip_turn_plans", ["episode_id"])
    op.add_column("clip_prompt_revisions", sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    with op.batch_alter_table("clip_prompt_revisions") as batch:
        batch.drop_column("active")
    op.drop_index("ix_clip_turn_plans_episode_id", table_name="clip_turn_plans")
    op.drop_table("clip_turn_plans")
    op.drop_table("candidate_speech_windows")
    op.drop_table("voice_roster_settings")
    op.drop_index("ix_voice_profiles_project_id", table_name="voice_profiles")
    op.drop_table("voice_profiles")
