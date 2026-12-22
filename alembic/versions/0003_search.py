"""Support long release slugs and indexed fuzzy lookup."""

from alembic import op

revision = "0003_search"
down_revision = "0002_stage2"
branch_labels = None
depends_on = None

COLUMNS = ("title_ru", "title_en", "title_jp", "slug")
TABLES = ("anime_external_ids", "schedule_entries", "updates")


def upgrade():
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN external_id TYPE varchar(512)")
    for column in COLUMNS:
        op.execute(f"CREATE INDEX ix_anime_{column}_trgm ON anime USING gin ({column} gin_trgm_ops)")
    op.execute("CREATE INDEX ix_jobs_completed_key ON jobs (job_key, updated_at) WHERE state='done'")


def downgrade():
    op.drop_index("ix_jobs_completed_key", table_name="jobs")
    for column in COLUMNS:
        op.drop_index(f"ix_anime_{column}_trgm", table_name="anime")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN external_id TYPE varchar(128)")
