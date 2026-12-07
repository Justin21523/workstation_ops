"""Repair the pipeline event FK rewritten by the SQLite pipeline table rebuild."""

from alembic import op

revision = "k2738d9e0f1"
down_revision = "j1627c8d9e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE pipeline_run_events RENAME TO pipeline_run_events_old")
    op.execute(
        """
        CREATE TABLE pipeline_run_events (
            run_id CHAR(32) NOT NULL,
            sequence INTEGER NOT NULL,
            event_type VARCHAR(60) NOT NULL,
            previous_status VARCHAR(40), next_status VARCHAR(40),
            payload_json JSON NOT NULL,
            actor_type VARCHAR(32) NOT NULL, actor_id VARCHAR(160),
            correlation_id VARCHAR(160), id CHAR(32) NOT NULL,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            CONSTRAINT pk_pipeline_run_events PRIMARY KEY (id),
            CONSTRAINT fk_pipeline_run_events_run_id_pipeline_runs
                FOREIGN KEY(run_id) REFERENCES pipeline_runs (id) ON DELETE CASCADE,
            CONSTRAINT pipeline_event_sequence_unique UNIQUE (run_id, sequence)
        )
        """
    )
    op.execute(
        """
        INSERT INTO pipeline_run_events
        SELECT run_id, sequence, event_type, previous_status, next_status,
               payload_json, actor_type, actor_id, correlation_id, id, created_at
        FROM pipeline_run_events_old
        """
    )
    op.execute("DROP TABLE pipeline_run_events_old")
    op.execute("CREATE INDEX ix_pipeline_run_events_run_id ON pipeline_run_events (run_id)")


def downgrade() -> None:
    # This revision only repairs references; keeping the corrected FK is the
    # safe downgrade behavior for an existing SQLite database.
    pass
