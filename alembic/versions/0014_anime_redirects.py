"""Keep retired catalog identifiers and the original records for audit."""

from alembic import op

revision = "0014_anime_redirects"
down_revision = "0013_studio_labels"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE anime_redirects (
            old_id bigint PRIMARY KEY, old_slug text,
            anime_id bigint NOT NULL REFERENCES anime(id) ON DELETE RESTRICT,
            reason text NOT NULL, originals jsonb NOT NULL,
            merged_at timestamptz NOT NULL DEFAULT now(),
            CHECK (old_id <> anime_id)
        )
    """)
    op.execute("CREATE INDEX ix_redirect_slug ON anime_redirects(old_slug)")
    op.execute("CREATE INDEX ix_redirect_anime ON anime_redirects(anime_id)")
    op.execute("CREATE INDEX ix_video_episode_fk ON video_sources(episode_id)")
    op.execute("CREATE INDEX ix_video_translation_fk ON video_sources(translation_id)")
    op.execute("CREATE INDEX ix_anime_identity_year ON anime(year,kind,episodes_total)")


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM anime_redirects) THEN
            RAISE EXCEPTION 'Restore the pre-merge backup before dropping redirects';
        END IF;
    END $$""")
    op.drop_index("ix_anime_identity_year", table_name="anime")
    op.drop_index("ix_video_episode_fk", table_name="video_sources")
    op.drop_index("ix_video_translation_fk", table_name="video_sources")
    op.drop_table("anime_redirects")
