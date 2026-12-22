"""Independent limit for optional MAL score imports."""

from alembic import op

revision = "0006_jikan"
down_revision = "0005_anipex"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "INSERT INTO source_state(source,rate_limit_rps,burst,concurrency) VALUES ('jikan',0.25,1,1) ON CONFLICT DO NOTHING"
    )
    op.execute("CREATE INDEX ix_section_history ON jobs(job_key, created_at) WHERE kind='sync_section'")


def downgrade():
    op.drop_index("ix_section_history", table_name="jobs")
    op.execute("DELETE FROM source_state WHERE source='jikan'")
