"""Add trim_cut_frames and trim_latent_path to candidate_speech_windows for trim-aware continuation.

Additive only. Downgrade drops both nullable columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "i8j9k0l1m2n3"
down_revision: str | None = "h7i8j9k0l1m2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("candidate_speech_windows", sa.Column("trim_cut_frames", sa.Integer(), nullable=True))
    op.add_column("candidate_speech_windows", sa.Column("trim_latent_path", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("candidate_speech_windows") as batch:
        batch.drop_column("trim_latent_path")
        batch.drop_column("trim_cut_frames")
