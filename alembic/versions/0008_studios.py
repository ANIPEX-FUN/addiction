"""Production studios and indexed credits derived from anime.studios."""

from alembic import op

revision = "0008_studios"
down_revision = "0007_anipex_score"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE studios (
            id bigserial PRIMARY KEY, name text NOT NULL, slug text UNIQUE NOT NULL,
            mal_id integer, description text, description_ru text, established date,
            website text, logo bytea, next_sync_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE UNIQUE INDEX ix_studios_name ON studios (lower(name))")
    op.execute("""
        CREATE TABLE anime_studios (
            anime_id bigint REFERENCES anime(id) ON DELETE CASCADE,
            studio_id bigint REFERENCES studios(id) ON DELETE CASCADE,
            PRIMARY KEY (anime_id, studio_id)
        )
    """)
    op.execute("CREATE INDEX ix_studio_credits ON anime_studios(studio_id, anime_id)")
