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
