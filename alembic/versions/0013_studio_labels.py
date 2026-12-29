"""Resolve aliases when indexing credits, preserving original provider arrays and slugs."""

import sqlalchemy as sa

from alembic import op
from app.domain.studio_labels import LABELS

revision = "0013_studio_labels"
down_revision = "0012_premiere_iso"
branch_labels = None
depends_on = None


def rebuild(mapped):
    labels = (
        """SELECT DISTINCT label FROM unnest(NEW.studios) s
           LEFT JOIN studio_labels l ON l.alias = lower(btrim(s))
           CROSS JOIN LATERAL unnest(coalesce(l.names, ARRAY[btrim(s)])) label
           WHERE btrim(s) <> '' ORDER BY label"""
        if mapped else
        """SELECT DISTINCT btrim(s) AS label FROM unnest(NEW.studios) s
           WHERE btrim(s) <> '' ORDER BY label"""
    )
    op.execute(f"""
        CREATE OR REPLACE FUNCTION sync_anime_studios() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM anime_studios WHERE anime_id = NEW.id;
            INSERT INTO anime_studios SELECT NEW.id, ensure_studio(label)
            FROM ({labels}) names ON CONFLICT DO NOTHING;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        UPDATE anime SET studios = studios WHERE EXISTS (
            SELECT FROM unnest(studios) s JOIN studio_labels l ON lower(btrim(s)) = l.alias
            WHERE l.names <> ARRAY[btrim(s)]
        )
    """)


def upgrade():
    op.execute("CREATE TABLE studio_labels (alias text PRIMARY KEY, names text[] NOT NULL)")
    op.get_bind().execute(
        sa.text("INSERT INTO studio_labels VALUES (:alias, :names)"),
        [{"alias": alias, "names": names} for alias, names in LABELS.items()],
    )
    rebuild(True)


def downgrade():
    rebuild(False)
    op.drop_table("studio_labels")
