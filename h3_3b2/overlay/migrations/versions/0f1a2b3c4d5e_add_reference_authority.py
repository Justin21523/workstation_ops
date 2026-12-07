"""add generic reference identity and preset authority"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0f1a2b3c4d5e"
down_revision: str | None = "b3c4d5e6f718"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "reference_entities",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("entity_type", sa.String(length=80), nullable=False, server_default="CHARACTER"),
        sa.Column("notes", sa.Text()),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        _id(),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "key", name="entity_key_per_project"),
    )
    op.create_index("ix_reference_entities_project_id", "reference_entities", ["project_id"])
    op.create_table(
        "reference_subjects",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("notes", sa.Text()),
        _id(),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["reference_entities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "key", name="subject_key_per_project"),
    )
    op.create_index("ix_reference_subjects_project_id", "reference_subjects", ["project_id"])
    op.create_index("ix_reference_subjects_entity_id", "reference_subjects", ["entity_id"])
    op.create_table(
        "reference_speakers",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("notes", sa.Text()),
        _id(),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["subject_id"], ["reference_subjects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["entity_id"], ["reference_entities.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "key", name="speaker_key_per_project"),
    )
    op.create_index("ix_reference_speakers_project_id", "reference_speakers", ["project_id"])
    op.create_index("ix_reference_speakers_subject_id", "reference_speakers", ["subject_id"])
    op.create_index("ix_reference_speakers_entity_id", "reference_speakers", ["entity_id"])
    op.create_table(
        "reference_presets",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_locked", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        _id(),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "key", "version", name="preset_key_version_per_project"),
    )
    op.create_index("ix_reference_presets_project_id", "reference_presets", ["project_id"])
    op.create_table(
        "reference_preset_members",
        sa.Column("preset_id", sa.Uuid(), nullable=False),
        sa.Column("reference_id", sa.Uuid(), nullable=False),
        sa.Column("subject_id", sa.Uuid()),
        sa.Column("speaker_id", sa.Uuid()),
        sa.Column("slot_kind", sa.String(length=11), nullable=False),
        sa.Column("slot_index", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=80), nullable=False),
        sa.Column("is_primary_voice", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text()),
        _id(),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["preset_id"], ["reference_presets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reference_id"], ["references.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["subject_id"], ["reference_subjects.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["speaker_id"], ["reference_speakers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("preset_id", "slot_kind", "slot_index", name="preset_slot_unique"),
        sa.CheckConstraint("slot_index >= 1", name="preset_slot_index_positive"),
    )
    op.create_index(
        "ix_reference_preset_members_preset_id", "reference_preset_members", ["preset_id"]
    )
    op.create_index(
        "ix_reference_preset_members_reference_id", "reference_preset_members", ["reference_id"]
    )


def downgrade() -> None:
    op.drop_table("reference_preset_members")
    op.drop_table("reference_presets")
    op.drop_table("reference_speakers")
    op.drop_table("reference_subjects")
    op.drop_table("reference_entities")
