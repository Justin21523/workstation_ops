"""Add StoryEventType.MEMORY_DELTA_CONFIRMED to the story_events CHECK constraint.

LF2-R4T-F14-B3-1: StoryEvent.event_type is a non-native SQLAlchemy Enum
(native_enum=False, create_constraint=True), so it is enforced by a CHECK
constraint rebuilt via SQLite batch mode -- this is the single schema change
authorized for B3-1. No other column/table/index changes. No historical
StoryEvent row is modified by this migration.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f5g6h7i8j9k0"
down_revision: str | None = "e4f5g6h7i8j9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EXISTING_VALUES = (
    "BIBLE_UPDATED", "HIERARCHY_REVISION_CONFIRMED", "HIERARCHY_REVISION_REJECTED",
    "MEMORY_PROPOSED", "MEMORY_CONFIRMED", "MEMORY_REJECTED", "CANDIDATE_RENDERED",
    "CANDIDATE_REJECTED", "CANDIDATE_APPROVED", "CANONICAL_STATE_UPDATED",
    "PACING_EVALUATED", "MANUAL_OVERRIDE",
)
_NEW_VALUE = "MEMORY_DELTA_CONFIRMED"


def upgrade() -> None:
    with op.batch_alter_table("story_events", schema=None) as batch_op:
        batch_op.alter_column(
            "event_type",
            existing_type=sa.Enum(*_EXISTING_VALUES, name="story_event_type", native_enum=False, create_constraint=True),
            type_=sa.Enum(*_EXISTING_VALUES, _NEW_VALUE, name="story_event_type", native_enum=False, create_constraint=True),
            existing_nullable=False,
        )


def downgrade() -> None:
    # A downgrade that silently rebuilds the table would drop any
    # MEMORY_DELTA_CONFIRMED row's ability to satisfy the narrower CHECK
    # constraint. Refuse rather than corrupt/lose real canonical event
    # history -- this is a deliberate guard, not an oversight.
    bind = op.get_bind()
    existing = bind.execute(
        sa.text("SELECT COUNT(*) FROM story_events WHERE event_type = :event_type"),
        {"event_type": _NEW_VALUE},
    ).scalar()
    if existing:
        raise RuntimeError(
            f"Refusing to downgrade: {existing} story_events row(s) use "
            f"event_type={_NEW_VALUE!r}, which the prior schema version cannot "
            "represent. Remove or migrate those rows before downgrading."
        )
    with op.batch_alter_table("story_events", schema=None) as batch_op:
        batch_op.alter_column(
            "event_type",
            existing_type=sa.Enum(*_EXISTING_VALUES, _NEW_VALUE, name="story_event_type", native_enum=False, create_constraint=True),
            type_=sa.Enum(*_EXISTING_VALUES, name="story_event_type", native_enum=False, create_constraint=True),
            existing_nullable=False,
        )
