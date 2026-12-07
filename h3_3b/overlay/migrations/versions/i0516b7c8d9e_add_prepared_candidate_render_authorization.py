"""Separate candidate preparation from explicit render authorization."""

from alembic import op
import sqlalchemy as sa

revision = "i0516b7c8d9e"
down_revision = "h9405a6b7c8d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite cannot alter a CHECK constraint in place.  Rebuild only this
    # table so existing candidates, indexes, and all immutable evidence remain
    # intact while adding the explicit PREPARED state.
    op.execute("PRAGMA legacy_alter_table=ON")
    op.execute("ALTER TABLE candidates RENAME TO candidates_old")
    op.execute(
        """
        CREATE TABLE candidates (
            clip_id CHAR(32) NOT NULL,
            candidate_number INTEGER NOT NULL,
            status VARCHAR(14) NOT NULL,
            parent_candidate_id CHAR(32),
            retry_action VARCHAR(16),
            clip_spec_json JSON NOT NULL,
            final_prompt TEXT,
            seed BIGINT,
            workflow_profile_id CHAR(32),
            workflow_profile_version INTEGER,
            workflow_snapshot_json JSON NOT NULL,
            video_context INTEGER,
            audio_context INTEGER,
            prompt_master_version VARCHAR(120),
            manual_override_json JSON NOT NULL,
            video_path TEXT,
            latent_path TEXT,
            canonical_video_path TEXT,
            canonical_latent_path TEXT,
            output_metadata_json JSON NOT NULL,
            qc_review_json JSON NOT NULL,
            rejection_reason TEXT,
            review_notes TEXT,
            rendered_at DATETIME,
            approved_at DATETIME,
            rejected_at DATETIME,
            id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            CONSTRAINT pk_candidates PRIMARY KEY (id),
            CONSTRAINT ck_candidates_candidate_audio_context_nonnegative CHECK (audio_context IS NULL OR audio_context >= 0),
            CONSTRAINT ck_candidates_candidate_number_positive CHECK (candidate_number >= 1),
            CONSTRAINT ck_candidates_candidate_seed_nonnegative CHECK (seed IS NULL OR seed >= 0),
            CONSTRAINT ck_candidates_candidate_video_context_nonnegative CHECK (video_context IS NULL OR video_context >= 0),
            CONSTRAINT fk_candidates_clip_id_clips FOREIGN KEY(clip_id) REFERENCES clips (id) ON DELETE CASCADE,
            CONSTRAINT fk_candidates_parent_candidate_id_candidates FOREIGN KEY(parent_candidate_id) REFERENCES candidates (id) ON DELETE SET NULL,
            CONSTRAINT fk_candidates_workflow_profile_id_workflow_profiles FOREIGN KEY(workflow_profile_id) REFERENCES workflow_profiles (id) ON DELETE RESTRICT,
            CONSTRAINT candidate_number_per_clip UNIQUE (clip_id, candidate_number),
            CONSTRAINT ck_candidates_candidate_status CHECK (status IN ('PLANNED', 'PREPARED', 'QUEUED', 'GENERATING', 'RENDERED', 'REVIEW_PENDING', 'APPROVED', 'REJECTED', 'FAILED', 'ABORTED')),
            CONSTRAINT ck_candidates_retry_action CHECK (retry_action IN ('REROLL', 'REWRITE', 'SPEAKER_FIX_5CTX', 'MANUAL_EDIT', 'ROLLBACK'))
        )
        """
    )
    columns = "clip_id, candidate_number, status, parent_candidate_id, retry_action, clip_spec_json, final_prompt, seed, workflow_profile_id, workflow_profile_version, workflow_snapshot_json, video_context, audio_context, prompt_master_version, manual_override_json, video_path, latent_path, canonical_video_path, canonical_latent_path, output_metadata_json, qc_review_json, rejection_reason, review_notes, rendered_at, approved_at, rejected_at, id, created_at, updated_at"
    op.execute(f"INSERT INTO candidates ({columns}) SELECT {columns} FROM candidates_old")
    op.execute("DROP TABLE candidates_old")
    op.execute("PRAGMA legacy_alter_table=OFF")
    op.execute("CREATE INDEX ix_candidates_clip_id ON candidates (clip_id)")
    op.execute("CREATE INDEX ix_candidates_parent_candidate_id ON candidates (parent_candidate_id)")
    op.execute("CREATE INDEX ix_candidates_workflow_profile_id ON candidates (workflow_profile_id)")
    op.add_column("render_jobs", sa.Column("render_authorized_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("render_jobs", "render_authorized_at")
    # The candidate check constraint is additive. Avoid rebuilding this table:
    # SQLite would rewrite foreign keys in pipeline tables to candidates_old.
    return
    # Prevent SQLite from rewriting foreign keys in pipeline tables while the
    # temporary table name is used during this rebuild.
    op.execute("PRAGMA legacy_alter_table=ON")
    op.execute("ALTER TABLE candidates RENAME TO candidates_old")
    op.execute(
        """
        CREATE TABLE candidates (
            clip_id CHAR(32) NOT NULL,
            candidate_number INTEGER NOT NULL,
            status VARCHAR(14) NOT NULL,
            parent_candidate_id CHAR(32),
            retry_action VARCHAR(16),
            clip_spec_json JSON NOT NULL,
            final_prompt TEXT,
            seed BIGINT,
            workflow_profile_id CHAR(32),
            workflow_profile_version INTEGER,
            workflow_snapshot_json JSON NOT NULL,
            video_context INTEGER,
            audio_context INTEGER,
            prompt_master_version VARCHAR(120),
            manual_override_json JSON NOT NULL,
            video_path TEXT,
            latent_path TEXT,
            canonical_video_path TEXT,
            canonical_latent_path TEXT,
            output_metadata_json JSON NOT NULL,
            qc_review_json JSON NOT NULL,
            rejection_reason TEXT,
            review_notes TEXT,
            rendered_at DATETIME,
            approved_at DATETIME,
            rejected_at DATETIME,
            id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            CONSTRAINT pk_candidates PRIMARY KEY (id),
            CONSTRAINT ck_candidates_candidate_audio_context_nonnegative CHECK (audio_context IS NULL OR audio_context >= 0),
            CONSTRAINT ck_candidates_candidate_number_positive CHECK (candidate_number >= 1),
            CONSTRAINT ck_candidates_candidate_seed_nonnegative CHECK (seed IS NULL OR seed >= 0),
            CONSTRAINT ck_candidates_candidate_video_context_nonnegative CHECK (video_context IS NULL OR video_context >= 0),
            CONSTRAINT fk_candidates_clip_id_clips FOREIGN KEY(clip_id) REFERENCES clips (id) ON DELETE CASCADE,
            CONSTRAINT fk_candidates_parent_candidate_id_candidates FOREIGN KEY(parent_candidate_id) REFERENCES candidates (id) ON DELETE SET NULL,
            CONSTRAINT fk_candidates_workflow_profile_id_workflow_profiles FOREIGN KEY(workflow_profile_id) REFERENCES workflow_profiles (id) ON DELETE RESTRICT,
            CONSTRAINT candidate_number_per_clip UNIQUE (clip_id, candidate_number),
            CONSTRAINT ck_candidates_candidate_status CHECK (status IN ('PLANNED', 'QUEUED', 'GENERATING', 'RENDERED', 'REVIEW_PENDING', 'APPROVED', 'REJECTED', 'FAILED', 'ABORTED')),
            CONSTRAINT ck_candidates_retry_action CHECK (retry_action IN ('REROLL', 'REWRITE', 'SPEAKER_FIX_5CTX', 'MANUAL_EDIT', 'ROLLBACK'))
        )
        """
    )
    columns = "clip_id, candidate_number, status, parent_candidate_id, retry_action, clip_spec_json, final_prompt, seed, workflow_profile_id, workflow_profile_version, workflow_snapshot_json, video_context, audio_context, prompt_master_version, manual_override_json, video_path, latent_path, canonical_video_path, canonical_latent_path, output_metadata_json, qc_review_json, rejection_reason, review_notes, rendered_at, approved_at, rejected_at, id, created_at, updated_at"
    op.execute(
        f"INSERT INTO candidates ({columns}) SELECT {columns} FROM candidates_old WHERE status != 'PREPARED'"
    )
    op.execute("DROP TABLE candidates_old")
    op.execute("CREATE INDEX ix_candidates_clip_id ON candidates (clip_id)")
    op.execute("CREATE INDEX ix_candidates_parent_candidate_id ON candidates (parent_candidate_id)")
    op.execute("CREATE INDEX ix_candidates_workflow_profile_id ON candidates (workflow_profile_id)")
    op.execute("PRAGMA legacy_alter_table=OFF")
