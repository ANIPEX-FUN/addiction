"""Register AniLib as an optional authenticated search provider."""

from alembic import op

revision = "0010_anilib_search"
down_revision = "0009_search_names"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        INSERT INTO source_state(source,rate_limit_rps,burst,concurrency)
        VALUES ('anilib',0.4,1,1) ON CONFLICT DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM source_state WHERE source='anilib'")
