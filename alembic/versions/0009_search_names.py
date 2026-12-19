"""Indexed normalized names for multilingual catalog search."""

from alembic import op

revision = "0009_search_names"
down_revision = "0008_studios"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        INSERT INTO source_state(source,rate_limit_rps,burst,concurrency)
        VALUES ('anixart',0.4,1,1),('dreamcast',0.25,1,1) ON CONFLICT DO NOTHING
    """)
    # The same function normalizes stored names and bound query strings.
    expr = "lower(normalize(value, NFKC))"
    for char, roman in {
        "ж": "zh",
        "х": "kh",
        "ц": "ts",
        "ч": "ch",
        "ш": "sh",
        "щ": "shch",
        "ю": "yu",
        "я": "ya",
    }.items():
        expr = f"replace({expr}, '{char}', '{roman}')"
    op.execute(f"""
        CREATE FUNCTION search_key(value text) RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
            SELECT regexp_replace(translate({expr},'абвгдеёзийклмнопрстуфыэьъ','abvgdeezijklmnoprstufye'),
                                  '[^[:alnum:]]+', '', 'g')
        $$
    """)
    op.execute("""
        CREATE TABLE search_names (
            anime_id bigint NOT NULL REFERENCES anime(id) ON DELETE CASCADE,
            slot bigint NOT NULL, name text NOT NULL, folded text GENERATED ALWAYS AS (search_key(name)) STORED,
            PRIMARY KEY (anime_id, slot)
        )
    """)
    # Positive slots are anime_titles IDs. Non-positive slots belong to the main row.
    op.execute("""
        CREATE FUNCTION sync_search_main() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND (OLD.title_ru, OLD.title_en, OLD.title_jp, OLD.slug)
                IS NOT DISTINCT FROM (NEW.title_ru, NEW.title_en, NEW.title_jp, NEW.slug) THEN RETURN NEW; END IF;
            DELETE FROM search_names WHERE anime_id = NEW.id AND slot <= 0;
            INSERT INTO search_names(anime_id,slot,name)
                SELECT NEW.id, -pos, title FROM unnest(ARRAY[NEW.title_ru, NEW.title_en, NEW.title_jp, NEW.slug])
                WITH ORDINALITY AS t(title,pos) WHERE title IS NOT NULL;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION sync_search_alias() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                DELETE FROM search_names WHERE anime_id = OLD.anime_id AND slot = OLD.id;
            END IF;
            IF TG_OP <> 'DELETE' THEN
                INSERT INTO search_names(anime_id,slot,name) VALUES (NEW.anime_id, NEW.id, NEW.title);
            END IF;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER search_main AFTER INSERT OR UPDATE OF title_ru,title_en,title_jp,slug ON anime
        FOR EACH ROW EXECUTE FUNCTION sync_search_main()
    """)
    op.execute("""
        CREATE TRIGGER search_alias AFTER INSERT OR DELETE OR UPDATE OF anime_id,title ON anime_titles
        FOR EACH ROW EXECUTE FUNCTION sync_search_alias()
    """)
