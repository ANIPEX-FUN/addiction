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
