"""Share archive bodies and maintain per-title playback statistics."""

from alembic import op

revision = "0016_catalog_storage"
down_revision = "0015_read_capacity"
branch_labels = None
depends_on = None

# A NULL episode_id can provide title-level availability but is not an episode.
VIDEO = """
SELECT anime_id, max(until_at) AS video_until,
       coalesce(array_agg(until_at ORDER BY episode_id)
                FILTER (WHERE episode_id IS NOT NULL), '{{}}') AS episode_expiries
FROM (
  SELECT anime_id, episode_id, max(coalesce(expires_at,'infinity'::timestamptz)) AS until_at
  FROM video_sources
  WHERE state='ready' AND (expires_at IS NOT NULL OR kind='embed') {scope}
  GROUP BY anime_id, episode_id
) v GROUP BY anime_id
"""
COMPONENTS = {
    "video_sources": ("video_until, episode_expiries", "v.video_until, coalesce(v.episode_expiries,'{{}}')", VIDEO),
    "episodes": (
        "released",
        "coalesce(v.n,0)",
        "SELECT anime_id,count(*) AS n FROM episodes WHERE is_released {scope} GROUP BY anime_id",
    ),
    "translations": (
        "translations",
        "coalesce(v.n,0)",
        "SELECT anime_id,count(*) AS n FROM translations WHERE true {scope} GROUP BY anime_id",
    ),
}


def upgrade():
    op.execute("ALTER TABLE episodes ADD COLUMN is_synthetic boolean")
    op.execute("CREATE TABLE snapshot_payloads (digest bytea PRIMARY KEY, body jsonb NOT NULL)")
    op.execute("""ALTER TABLE raw_snapshots ALTER COLUMN payload DROP NOT NULL,
        ADD COLUMN payload_digest bytea REFERENCES snapshot_payloads(digest),
        ADD CONSTRAINT snapshot_one_body CHECK ((payload IS NULL) <> (payload_digest IS NULL)) NOT VALID""")
    op.execute("CREATE INDEX ix_raw_snapshots_payload_digest ON raw_snapshots(payload_digest)")
    # Hash the stored JSON, since the upstream hash can precede redaction.
    op.execute("""
    CREATE FUNCTION share_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.payload IS NULL THEN RETURN NEW; END IF;
      NEW.payload_digest := sha256(convert_to(NEW.payload::text, 'UTF8'));
      LOOP
        INSERT INTO snapshot_payloads VALUES(NEW.payload_digest, NEW.payload)
          ON CONFLICT DO NOTHING;
        EXIT WHEN FOUND;
        PERFORM 1 FROM snapshot_payloads WHERE digest=NEW.payload_digest FOR KEY SHARE;
        EXIT WHEN FOUND;
      END LOOP;
      NEW.payload := NULL;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER share_snapshot BEFORE INSERT OR UPDATE OF payload ON raw_snapshots
                  FOR EACH ROW EXECUTE FUNCTION share_snapshot()""")
    op.execute("""CREATE TABLE title_stats (
      anime_id bigint PRIMARY KEY REFERENCES anime(id) ON DELETE CASCADE,
      released integer NOT NULL DEFAULT 0, translations integer NOT NULL DEFAULT 0,
      video_until timestamptz, episode_expiries timestamptz[] NOT NULL DEFAULT '{}'
    )""")
    op.execute("LOCK TABLE video_sources, translations IN SHARE ROW EXCLUSIVE MODE")
    for table, (cols, values, query) in COMPONENTS.items():
        assignments = ", ".join(f"{c}=excluded.{c}" for c in cols.split(", "))
        upsert = f"""INSERT INTO title_stats(anime_id,{cols})
          SELECT a.id,{values} FROM anime a LEFT JOIN ({{query}}) v ON v.anime_id=a.id
          {{condition}} ON CONFLICT(anime_id) DO UPDATE SET {assignments}
          WHERE ROW({",".join("title_stats." + c for c in cols.split(", "))})
            IS DISTINCT FROM ROW({",".join("excluded." + c for c in cols.split(", "))})"""
        op.execute(upsert.format(query=query.format(scope=""), condition="WHERE true"))
        refresh = upsert.format(query=query.format(scope="AND anime_id=target"), condition="WHERE a.id=target")
        # Transition tables reduce a batch of hundreds of links to one refresh per title.
        for event, refs, changed in [
            ("insert", "NEW TABLE AS added", "SELECT anime_id FROM added"),
            ("delete", "OLD TABLE AS removed", "SELECT anime_id FROM removed"),
            (
                "update",
                "OLD TABLE AS removed NEW TABLE AS added",
                "SELECT anime_id FROM added UNION SELECT anime_id FROM removed",
            ),
        ]:
            name = f"stats_{table}_{event}"
            op.execute(f"""
            CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE target bigint;
            BEGIN
              FOR target IN SELECT DISTINCT anime_id FROM ({changed}) changed ORDER BY anime_id LOOP
                PERFORM pg_advisory_xact_lock(16201, hashint8(target));
                {refresh};
              END LOOP;
              RETURN NULL;
            END $$""")
            op.execute(f"""CREATE TRIGGER {name} AFTER {event} ON {table} REFERENCING {refs}
                        FOR EACH STATEMENT EXECUTE FUNCTION {name}()""")
    op.execute("CREATE INDEX ix_title_stats_video_until ON title_stats(video_until)")
    op.execute("""CREATE VIEW title_availability AS
      SELECT anime_id,released,translations,coalesce(video_until>now(),false) AS has_video,
             video_until,(SELECT count(*) FROM unnest(episode_expiries) e WHERE e>now()) AS available_episodes
      FROM title_stats""")


def downgrade():
    for table in COMPONENTS:
        for event in ("insert", "delete", "update"):
            name = f"stats_{table}_{event}"
            op.execute(f"DROP TRIGGER {name} ON {table}")
            op.execute(f"DROP FUNCTION {name}()")
    op.execute("DROP VIEW title_availability")
    op.execute("DROP TABLE title_stats")
    op.execute("DROP TRIGGER share_snapshot ON raw_snapshots")
    op.execute("DROP FUNCTION share_snapshot()")
    op.execute("ALTER TABLE raw_snapshots DROP CONSTRAINT snapshot_one_body")
    op.execute("""UPDATE raw_snapshots s SET payload=p.body FROM snapshot_payloads p
                  WHERE p.digest=s.payload_digest""")
    op.execute("ALTER TABLE raw_snapshots ALTER COLUMN payload SET NOT NULL, DROP COLUMN payload_digest")
    op.execute("DROP TABLE snapshot_payloads")
    op.execute("ALTER TABLE episodes DROP COLUMN is_synthetic")
