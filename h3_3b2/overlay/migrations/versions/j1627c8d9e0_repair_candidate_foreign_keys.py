"""Repair SQLite foreign keys rewritten during the prepared-candidate migration."""

from alembic import op

revision = "j1627c8d9e0"
down_revision = "i0516b7c8d9e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite rewrote references in these two existing tables to candidates_old
    # when the previous migration renamed candidates. Rebuild only the affected
    # tables, preserving every row and constraint while restoring the target.
    op.execute("ALTER TABLE pipeline_runs RENAME TO pipeline_runs_old")
    op.execute("ALTER TABLE render_jobs RENAME TO render_jobs_old")
    op.execute(
        """
        CREATE TABLE pipeline_runs (
            episode_id CHAR(32) NOT NULL,
            clip_id CHAR(32), candidate_id CHAR(32),
            stage VARCHAR(40) NOT NULL, status VARCHAR(40) NOT NULL,
            automation_mode VARCHAR(40) NOT NULL,
            last_successful_stage VARCHAR(40), retry_count INTEGER NOT NULL,
            error_code VARCHAR(160), error_message TEXT,
            actor_type VARCHAR(32) NOT NULL, actor_id VARCHAR(160),
            idempotency_key VARCHAR(240) NOT NULL,
            started_at DATETIME, completed_at DATETIME,
            id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            planning_evidence_json JSON DEFAULT '{}' NOT NULL,
            CONSTRAINT pk_pipeline_runs PRIMARY KEY (id),
            CONSTRAINT fk_pipeline_runs_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE SET NULL,
            CONSTRAINT fk_pipeline_runs_episode_id_episodes FOREIGN KEY(episode_id) REFERENCES episodes (id) ON DELETE CASCADE,
            CONSTRAINT pipeline_run_idempotency_unique UNIQUE (idempotency_key),
            CONSTRAINT fk_pipeline_runs_clip_id_clips FOREIGN KEY(clip_id) REFERENCES clips (id) ON DELETE SET NULL
        )
        """
    )
    op.execute(
        """
        INSERT INTO pipeline_runs
        SELECT episode_id, clip_id, candidate_id, stage, status, automation_mode,
               last_successful_stage, retry_count, error_code, error_message,
               actor_type, actor_id, idempotency_key, started_at, completed_at,
               id, created_at, updated_at, planning_evidence_json
        FROM pipeline_runs_old
        """
    )
    op.execute("DROP TABLE pipeline_runs_old")
    for index_sql in (
        "CREATE INDEX ix_pipeline_runs_episode_id ON pipeline_runs (episode_id)",
        "CREATE INDEX ix_pipeline_runs_clip_id ON pipeline_runs (clip_id)",
        "CREATE INDEX ix_pipeline_runs_candidate_id ON pipeline_runs (candidate_id)",
    ):
        op.execute(index_sql)

    op.execute(
        """
        CREATE TABLE render_jobs (
            candidate_id CHAR(32) NOT NULL,
            attempt_number INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL,
            backend_key VARCHAR(160) NOT NULL,
            external_job_id VARCHAR(240), progress FLOAT NOT NULL,
            queued_at DATETIME, submitted_at DATETIME, started_at DATETIME,
            completed_at DATETIME, error_code VARCHAR(160), error_message TEXT,
            output_metadata_json JSON NOT NULL,
            id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            priority INTEGER DEFAULT '100' NOT NULL,
            retry_after DATETIME, retry_count INTEGER DEFAULT '0' NOT NULL,
            paused_at DATETIME, cancelled_at DATETIME, quarantined_at DATETIME,
            quarantine_reason TEXT, render_authorized_at DATETIME,
            CONSTRAINT pk_render_jobs PRIMARY KEY (id),
            CONSTRAINT ck_render_jobs_render_attempt_positive CHECK (attempt_number >= 1),
            CONSTRAINT ck_render_jobs_render_progress_range CHECK (progress >= 0 AND progress <= 1),
            CONSTRAINT fk_render_jobs_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE,
            CONSTRAINT render_attempt_per_candidate UNIQUE (candidate_id, attempt_number),
            CONSTRAINT ck_render_jobs_render_job_status CHECK (status IN ('CREATED', 'QUEUED', 'SUBMITTED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCEL_REQUESTED', 'CANCELLED', 'INTERRUPTED'))
        )
        """
    )
    op.execute(
        """
        INSERT INTO render_jobs
        SELECT candidate_id, attempt_number, status, backend_key, external_job_id,
               progress, queued_at, submitted_at, started_at, completed_at,
               error_code, error_message, output_metadata_json, id, created_at,
               updated_at, priority, retry_after, retry_count, paused_at,
               cancelled_at, quarantined_at, quarantine_reason,
               render_authorized_at
        FROM render_jobs_old
        """
    )
    op.execute("DROP TABLE render_jobs_old")
    op.execute("CREATE INDEX ix_render_jobs_candidate_id ON render_jobs (candidate_id)")
    op.execute("CREATE INDEX ix_render_jobs_external_job_id ON render_jobs (external_job_id)")


def downgrade() -> None:
    # This revision only repairs references; the preceding candidate schema
    # already has the same columns and valid references after the repair.
    pass
