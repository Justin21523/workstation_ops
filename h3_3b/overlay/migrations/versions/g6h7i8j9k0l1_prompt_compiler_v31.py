"""Add the r5-v3.1 prompt compiler tables (character/scene registry, Episode switch, Clip prompt revisions).

Additive only: no existing table or row is changed. Downgrade drops just these four tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "g6h7i8j9k0l1"
down_revision: str | None = "f5g6h7i8j9k0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _stamps() -> list[sa.Column]:
    return [sa.Column(n, sa.DateTime(), server_default=sa.func.now(), nullable=False) for n in ("created_at", "updated_at")]


def upgrade() -> None:
    project = lambda: sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)  # noqa: E731
    op.create_table(
        "prompt_characters", project(),
        sa.Column("speaker_key", sa.String(40), primary_key=True),
        sa.Column("character_id", sa.String(80), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("possessive", sa.String(12), nullable=False),
        sa.Column("appearance_text", sa.Text(), nullable=False),
        sa.Column("identity_marker", sa.String(200), nullable=False),
        sa.Column("appearance_status", sa.String(16), nullable=False),
        sa.Column("picture_reference_id", sa.Uuid(), nullable=False),
        sa.Column("original_audio_reference_id", sa.Uuid()),
        sa.Column("derived_audio_reference_id", sa.Uuid()),
        sa.Column("derived_audio_sha256", sa.String(64)),
        *_stamps(),
    )
    op.create_table(
        "prompt_scenes", project(),
        sa.Column("scene_id", sa.String(80), primary_key=True),
        *[sa.Column(n, sa.Text(), nullable=False) for n in ("location", "time_of_day", "lighting", "landmarks", "ambience")],
        sa.Column("people_policy", sa.String(16), nullable=False),
        sa.Column("default_blocking_json", sa.JSON(), nullable=False),
        sa.Column("reference_image_id", sa.Uuid()),
        sa.Column("reference_image_enabled", sa.Boolean(), nullable=False),
        sa.Column("source_note", sa.Text(), nullable=False),
        *_stamps(),
    )
    op.create_table(
        "episode_prompt_settings",
        sa.Column("episode_id", sa.Uuid(), sa.ForeignKey("episodes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("prompt_compiler", sa.String(8), nullable=False),
        sa.Column("default_scene_id", sa.String(80)),
        sa.Column("options_json", sa.JSON(), nullable=False),
        *_stamps(),
    )
    op.create_table(
        "clip_prompt_revisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("clip_id", sa.Uuid(), sa.ForeignKey("clips.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("compiler_version", sa.String(32), nullable=False),
        sa.Column("source_candidate_id", sa.Uuid(), nullable=False),
        sa.Column("scene_id", sa.String(80)),
        sa.Column("overrides_json", sa.JSON(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("prompt_sha256", sa.String(64), nullable=False),
        sa.Column("compile_log_json", sa.JSON(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("clip_id", "revision", name="clip_prompt_revision_number"),
    )
    op.create_index("ix_clip_prompt_revisions_clip_id", "clip_prompt_revisions", ["clip_id"])


def downgrade() -> None:
    for table in ("clip_prompt_revisions", "episode_prompt_settings", "prompt_scenes", "prompt_characters"):
        op.drop_table(table)
