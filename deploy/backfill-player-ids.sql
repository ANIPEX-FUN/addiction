-- Use only unambiguous Kodik material links. Keep existing IDs on conflict.
WITH materials AS (
    SELECT e.anime_id, r->>'kinopoisk_id' AS kp, r->>'imdb_id' AS imdb
    FROM raw_snapshots AS s
    CROSS JOIN LATERAL jsonb_array_elements(s.payload->'results') AS r
    JOIN anime_external_ids AS e ON e.source='kodik' AND e.external_id=r->>'id'
    WHERE s.source='kodik' AND s.operation IN ('catalog','detail','search','schedule')
), ids AS (
    SELECT anime_id, jsonb_strip_nulls(jsonb_build_object(
        'kinopoisk_id', CASE WHEN count(DISTINCT kp)=1 AND min(kp) ~ '^[1-9][0-9]*$' THEN min(kp) END,
        'imdb_id', CASE WHEN count(DISTINCT imdb)=1 AND min(imdb) ~ '^tt[0-9]+$' THEN min(imdb) END
    )) AS patch
    FROM materials GROUP BY anime_id
)
UPDATE anime AS a SET info=ids.patch || a.info
FROM ids WHERE a.id=ids.anime_id AND (ids.patch || a.info) IS DISTINCT FROM a.info;
