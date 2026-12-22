"""Retire JutSu without deleting historical records."""

from alembic import op

revision = "0002_stage2"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE jobs ADD COLUMN traceparent varchar(55)")
    op.execute("UPDATE source_state SET enabled=false WHERE source='jutsu'")
    op.execute(
        "UPDATE jobs SET state='failed', last_error='source retired', updated_at=now(),locked_at=NULL,locked_by=NULL WHERE source='jutsu' AND state IN ('queued','running')"
    )
    op.execute(
        "CREATE INDEX ix_jobs_refresh_lookup ON jobs (source, (payload->>'external_id'), updated_at) WHERE kind='sync_anime'"
    )


def downgrade():
    op.drop_column("jobs", "traceparent")
    op.drop_index("ix_jobs_refresh_lookup", table_name="jobs")
    op.execute("UPDATE source_state SET enabled=true WHERE source='jutsu'")
