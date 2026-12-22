"""Metadata for Anipex and independently refreshed sections."""

from alembic import op

revision = "0005_anipex"
down_revision = "0004_release_date"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("anime", "episodes"):
        op.execute(f"ALTER TABLE {table} ADD COLUMN info jsonb NOT NULL DEFAULT '{{}}'")
    op.execute("""CREATE TABLE anime_sections(
        anime_id bigint REFERENCES anime(id) ON DELETE CASCADE,
        section varchar(32), data jsonb NOT NULL, fetched_at timestamptz NOT NULL,
        PRIMARY KEY (anime_id, section))""")
    op.execute(
        "INSERT INTO source_state(source,rate_limit_rps,burst,concurrency) VALUES ('anilist',0.4,1,1) ON CONFLICT DO NOTHING"
    )
    op.execute("CREATE INDEX ix_translations_lower_name ON translations (lower(name),anime_id)")


def downgrade():
    op.execute("DELETE FROM source_state WHERE source='anilist'")
    op.drop_index("ix_translations_lower_name", table_name="translations")
    op.drop_table("anime_sections")
    for table in ("anime", "episodes"):
        op.drop_column(table, "info")
