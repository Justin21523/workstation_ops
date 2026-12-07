"""Repair candidate FKs left pointing at the SQLite rebuild table name."""

from alembic import op

revision = "s3849f0a1b2"
down_revision = "r4j1candsup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The prepared-candidate migration rebuilt candidates while other tables
    # still referenced the temporary candidates_old name. Rebuild only those
    # tables, with the same columns/constraints and the live candidates table.
    op.execute("PRAGMA legacy_alter_table=ON")
    op.execute(
        """
        CREATE TABLE story_ledger_entries_lf2k (
            episode_id CHAR(32) NOT NULL,
            clip_id CHAR(32) NOT NULL,
            candidate_id CHAR(32) NOT NULL,
            clip_index INTEGER NOT NULL,
            actual_ending_state_json JSON NOT NULL,
            first_speaker VARCHAR(160), last_speaker VARCHAR(160),
            context_json JSON NOT NULL,
            id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            CONSTRAINT pk_story_ledger_entries_lf2k PRIMARY KEY (id),
            CONSTRAINT ck_story_ledger_entries_ledger_clip_index_positive
                CHECK (clip_index >= 1),
            CONSTRAINT fk_story_ledger_entries_episode_id_episodes_lf2k
                FOREIGN KEY(episode_id) REFERENCES episodes (id) ON DELETE CASCADE,
            CONSTRAINT fk_story_ledger_entries_clip_id_clips_lf2k
                FOREIGN KEY(clip_id) REFERENCES clips (id) ON DELETE CASCADE,
            CONSTRAINT fk_story_ledger_entries_candidate_id_candidates_lf2k
                FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE RESTRICT,
            CONSTRAINT ledger_clip_per_episode_lf2k UNIQUE (episode_id, clip_id),
            CONSTRAINT ledger_index_per_episode_lf2k UNIQUE (episode_id, clip_index)
        )
        """
    )
    op.execute(
        """
        INSERT INTO story_ledger_entries_lf2k
        SELECT episode_id, clip_id, candidate_id, clip_index,
               actual_ending_state_json, first_speaker, last_speaker,
               context_json, id, created_at, updated_at
        FROM story_ledger_entries
        """
    )
    op.execute("DROP TABLE story_ledger_entries")
    op.execute("ALTER TABLE story_ledger_entries_lf2k RENAME TO story_ledger_entries")
    op.execute("CREATE INDEX ix_story_ledger_entries_episode_id ON story_ledger_entries (episode_id)")
    op.execute("CREATE INDEX ix_story_ledger_entries_clip_id ON story_ledger_entries (clip_id)")
    op.execute("CREATE INDEX ix_story_ledger_entries_candidate_id ON story_ledger_entries (candidate_id)")

    op.execute(
        """
        CREATE TABLE qc_jobs_lf2k (
            candidate_id CHAR(32) NOT NULL,
            input_checksum VARCHAR(128), requested_adapters_json JSON NOT NULL,
            status VARCHAR(32) NOT NULL, retry_count INTEGER NOT NULL,
            retry_after DATETIME, worker_id VARCHAR(160), error_message TEXT,
            result_json JSON NOT NULL, idempotency_key VARCHAR(240) NOT NULL,
            started_at DATETIME, completed_at DATETIME,
            id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            CONSTRAINT pk_qc_jobs_lf2k PRIMARY KEY (id),
            CONSTRAINT fk_qc_jobs_candidate_id_candidates_lf2k
                FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE,
            CONSTRAINT qc_job_idempotency_unique_lf2k UNIQUE (idempotency_key)
        )
        """
    )
    op.execute(
        """
        INSERT INTO qc_jobs_lf2k
        SELECT candidate_id, input_checksum, requested_adapters_json, status,
               retry_count, retry_after, worker_id, error_message, result_json,
               idempotency_key, started_at, completed_at, id, created_at, updated_at
        FROM qc_jobs
        """
    )
    op.execute("DROP TABLE qc_jobs")
    op.execute("ALTER TABLE qc_jobs_lf2k RENAME TO qc_jobs")
    op.execute("CREATE INDEX ix_qc_jobs_candidate_id ON qc_jobs (candidate_id)")

    op.execute(
        """
        CREATE TABLE clips_lf2k (
            episode_id CHAR(32) NOT NULL,
            act_id CHAR(32), scene_id CHAR(32), beat_id CHAR(32),
            clip_index INTEGER NOT NULL, status VARCHAR(14) NOT NULL,
            previous_canonical_clip_id CHAR(32), canonical_candidate_id CHAR(32),
            purpose TEXT, expected_ending_state_json JSON NOT NULL,
            actual_ending_state_json JSON NOT NULL,
            expected_first_speaker VARCHAR(160), expected_last_speaker VARCHAR(160),
            actual_first_speaker VARCHAR(160), actual_last_speaker VARCHAR(160),
            accepted_at DATETIME, id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            updated_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            planning_snapshot_json JSON, planning_fingerprint VARCHAR(128),
            CONSTRAINT pk_clips_lf2k PRIMARY KEY (id),
            CONSTRAINT ck_clips_clip_index_positive_lf2k CHECK (clip_index >= 1),
            CONSTRAINT fk_clips_act_id_acts_lf2k FOREIGN KEY(act_id) REFERENCES acts (id) ON DELETE SET NULL,
            CONSTRAINT fk_clips_beat_id_beats_lf2k FOREIGN KEY(beat_id) REFERENCES beats (id) ON DELETE SET NULL,
            CONSTRAINT fk_clips_canonical_candidate_id_candidates_lf2k FOREIGN KEY(canonical_candidate_id) REFERENCES candidates (id) ON DELETE SET NULL,
            CONSTRAINT fk_clips_episode_id_episodes_lf2k FOREIGN KEY(episode_id) REFERENCES episodes (id) ON DELETE CASCADE,
            CONSTRAINT fk_clips_previous_canonical_clip_id_clips_lf2k FOREIGN KEY(previous_canonical_clip_id) REFERENCES clips (id) ON DELETE SET NULL,
            CONSTRAINT fk_clips_scene_id_scenes_lf2k FOREIGN KEY(scene_id) REFERENCES scenes (id) ON DELETE SET NULL,
            CONSTRAINT clip_index_per_episode_lf2k UNIQUE (episode_id, clip_index),
            CONSTRAINT ck_clips_clip_status_lf2k CHECK (status IN ('PLANNED', 'PROMPT_READY', 'GENERATING', 'REVIEW_PENDING', 'ACCEPTED', 'BLOCKED'))
        )
        """
    )
    op.execute(
        """
        INSERT INTO clips_lf2k
        SELECT episode_id, act_id, scene_id, beat_id, clip_index, status,
               previous_canonical_clip_id, canonical_candidate_id, purpose,
               expected_ending_state_json, actual_ending_state_json,
               expected_first_speaker, expected_last_speaker,
               actual_first_speaker, actual_last_speaker, accepted_at, id,
               created_at, updated_at, planning_snapshot_json, planning_fingerprint
        FROM clips
        """
    )
    op.execute("DROP TABLE clips")
    op.execute("ALTER TABLE clips_lf2k RENAME TO clips")
    for index_sql in (
        "CREATE INDEX ix_clips_act_id ON clips (act_id)",
        "CREATE INDEX ix_clips_beat_id ON clips (beat_id)",
        "CREATE INDEX ix_clips_canonical_candidate_id ON clips (canonical_candidate_id)",
        "CREATE INDEX ix_clips_episode_id ON clips (episode_id)",
        "CREATE INDEX ix_clips_previous_canonical_clip_id ON clips (previous_canonical_clip_id)",
        "CREATE INDEX ix_clips_scene_id ON clips (scene_id)",
        "CREATE INDEX ix_clips_planning_fingerprint ON clips (planning_fingerprint)",
    ):
        op.execute(index_sql)
    op.execute("PRAGMA legacy_alter_table=OFF")


def downgrade() -> None:
    # Keep the corrected table layout while older migrations unwind. Their
    # downgrade paths already treat the candidate-FK repair as a compatibility
    # fix and do not require restoring the invalid candidates_old target.
    return
