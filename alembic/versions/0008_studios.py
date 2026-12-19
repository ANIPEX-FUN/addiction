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
    op.execute("""
        CREATE FUNCTION ensure_studio(label text) RETURNS bigint LANGUAGE plpgsql AS $$
        DECLARE
            sid bigint;
            base text := trim(both '-' from regexp_replace(lower(label), '[^a-z0-9]+', '-', 'g'));
            candidate text := coalesce(nullif(base, ''), 'studio-' || md5(lower(label)));
        BEGIN
            LOOP
                SELECT id INTO sid FROM studios WHERE lower(name) = lower(label);
                IF FOUND THEN RETURN sid; END IF;
                INSERT INTO studios(name, slug) VALUES (label, candidate)
                    ON CONFLICT DO NOTHING RETURNING id INTO sid;
                IF FOUND THEN RETURN sid; END IF;
                candidate := candidate || '-' || left(md5(lower(label)), 10);
            END LOOP;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION sync_anime_studios() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.studios IS NOT DISTINCT FROM NEW.studios THEN RETURN NEW; END IF;
            DELETE FROM anime_studios WHERE anime_id = NEW.id;
            INSERT INTO anime_studios
                SELECT NEW.id, ensure_studio(label) FROM (
                    SELECT DISTINCT btrim(s) AS label FROM unnest(NEW.studios) s
                    WHERE btrim(s) <> '' ORDER BY label
                ) names ON CONFLICT DO NOTHING;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER anime_studio_sync AFTER INSERT OR UPDATE OF studios ON anime
        FOR EACH ROW EXECUTE FUNCTION sync_anime_studios()
    """)
    op.execute("""
        SELECT ensure_studio(label) FROM (
            SELECT min(btrim(s)) AS label FROM anime CROSS JOIN LATERAL unnest(studios) s
            WHERE btrim(s) <> '' GROUP BY lower(btrim(s)) ORDER BY label
        ) names
    """)
    op.execute("""
        INSERT INTO anime_studios
        SELECT DISTINCT a.id, st.id FROM anime a CROSS JOIN LATERAL unnest(a.studios) s
        JOIN studios st ON lower(st.name) = lower(btrim(s))
    """)


def downgrade():
    op.execute("DROP TRIGGER anime_studio_sync ON anime")
    op.execute("DROP FUNCTION sync_anime_studios()")
    op.execute("DROP FUNCTION ensure_studio(text)")
    op.drop_table("anime_studios")
    op.drop_table("studios")
