"""Run python -m app.workers.deduplicate [--apply]. Each pair commits atomically."""

import argparse
import asyncio
import logging
from collections import defaultdict

from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.models import Anime, AnimeSection
from app.ingestion.identity import COLUMNS, NAMES, evidence, prepare


def candidates(rows):
    index = defaultdict(set)
    records = {}
    edges = defaultdict(dict)
    for row in rows:
        a = prepare(row)
        if not a["year"]:
            continue
        i = a["id"]
        records[i] = a
        seen = set()
        for name in a["all_names"]:
            group = index[a["year"], name]
            seen.update(group)
            group.add(i)
        for j in seen:
            reason = evidence(a, records[j])
            if reason:
                edges[i][j] = edges[j][i] = reason

    def priority(i):
        ids = records[i]["ids"]
        return ("shikimori" in ids, "mal" in ids, len(ids), -i)

    for i in sorted(edges, key=priority, reverse=True):
        # Every member must independently match every other member and no outsider.
        group = {i, *edges[i]}
        if i != max(group, key=priority) or any({j, *edges[j]} != group for j in group):
            continue
        for j in sorted(edges[i]):
            yield i, j, edges[i][j]


def combine(primary, secondary):
    if isinstance(primary, dict) and isinstance(secondary, dict):
        return {**secondary, **{k: combine(v, secondary.get(k)) for k, v in primary.items()}}
    if isinstance(primary, list) and isinstance(secondary, list):
        return primary + [x for x in secondary if x not in primary]
    return secondary if primary in (None, "", "unknown") and secondary else primary


# Lock parent rows first. Archive both versions of colliding metadata before moving children.
MOVE = """
INSERT INTO anime_redirects(old_id,old_slug,anime_id,reason,originals)
SELECT :old,slug,:keep,:reason,jsonb_build_object(
 'anime',(SELECT jsonb_agg(a) FROM anime a WHERE id IN (:keep,:old)),
 'sections',(SELECT jsonb_agg(s) FROM anime_sections s WHERE anime_id IN (:keep,:old)),
 'episodes',(SELECT jsonb_agg(e) FROM episodes e WHERE anime_id IN (:keep,:old)),
 'translations',(SELECT jsonb_agg(t) FROM translations t WHERE anime_id IN (:keep,:old)),
 'streams',(SELECT jsonb_agg(jsonb_build_array(v.id,v.stream_key,v.episode_id,v.translation_id))
            FROM video_sources v WHERE anime_id=:old),
 'ids',(SELECT jsonb_agg(x) FROM anime_external_ids x WHERE anime_id=:old),
 'freshness',(SELECT jsonb_agg(f) FROM data_freshness f WHERE entity_key=CAST(CAST(:old AS bigint) AS text)
                 AND entity_type IN ('anime','episodes','translations')))
 FROM anime WHERE id=:old;
UPDATE anime_redirects SET anime_id=:keep WHERE anime_id=:old;
UPDATE anime_external_ids SET anime_id=:keep WHERE anime_id=:old;
INSERT INTO anime_titles(anime_id,title,lang,kind)
 SELECT :keep,title,lang,kind FROM anime_titles WHERE anime_id=:old ON CONFLICT DO NOTHING;
INSERT INTO anime_titles(anime_id,title,lang,kind)
 SELECT :keep,name,'und','synonym' FROM anime a,
 unnest(ARRAY[a.title_ru,a.title_en,a.title_jp]) name WHERE id=:old AND name IS NOT NULL ON CONFLICT DO NOTHING;
UPDATE schedule_entries SET anime_id=:keep WHERE anime_id=:old;
UPDATE updates SET anime_id=:keep WHERE anime_id=:old;
UPDATE video_sources v SET episode_id=k.id FROM episodes o JOIN episodes k USING(season,number)
 WHERE o.anime_id=:old AND k.anime_id=:keep AND v.episode_id=o.id AND v.anime_id=:old;
UPDATE video_sources v SET translation_id=k.id FROM translations o JOIN translations k USING(source,translation_id)
 WHERE o.anime_id=:old AND k.anime_id=:keep AND v.translation_id=o.id AND v.anime_id=:old;
UPDATE episodes k SET title=coalesce(k.title,o.title),air_date=coalesce(k.air_date,o.air_date),
 info=o.info||k.info,is_released=k.is_released OR o.is_released
 FROM episodes o WHERE k.anime_id=:keep AND o.anime_id=:old AND k.season=o.season AND k.number=o.number;
UPDATE episodes o SET anime_id=:keep WHERE anime_id=:old AND NOT EXISTS
 (SELECT FROM episodes k WHERE k.anime_id=:keep AND k.season=o.season AND k.number=o.number);
UPDATE translations k SET name=coalesce(k.name,o.name),type=coalesce(k.type,o.type),player=coalesce(k.player,o.player),
 series_from=least(k.series_from,o.series_from),series_to=greatest(k.series_to,o.series_to)
 FROM translations o WHERE k.anime_id=:keep AND o.anime_id=:old AND k.source=o.source AND k.translation_id=o.translation_id;
UPDATE translations o SET anime_id=:keep WHERE anime_id=:old AND NOT EXISTS
 (SELECT FROM translations k WHERE k.anime_id=:keep AND k.source=o.source AND k.translation_id=o.translation_id);
WITH keys AS (SELECT id, concat_ws(':',CAST(:keep AS bigint),episode_id,coalesce(translation_id,0),
 substring(stream_key from '^[0-9]+:[0-9]+:[0-9]+:(.*)$')) AS new_key FROM video_sources
 WHERE anime_id=:old AND stream_key ~ '^[0-9]+:[0-9]+:[0-9]+:' AND episode_id IS NOT NULL)
 UPDATE video_sources v SET stream_key=keys.new_key FROM keys WHERE keys.id=v.id
 AND NOT EXISTS (SELECT FROM video_sources u WHERE u.stream_key=keys.new_key);
UPDATE video_sources SET anime_id=:keep WHERE anime_id=:old;
INSERT INTO data_freshness SELECT entity_type,CAST(CAST(:keep AS bigint) AS text),source,fetched_at,fresh_until,stale_until,last_error,updated_at
 FROM data_freshness WHERE entity_key=CAST(CAST(:old AS bigint) AS text) AND entity_type IN ('anime','episodes','translations')
 ON CONFLICT DO NOTHING;
DELETE FROM data_freshness WHERE entity_key=CAST(CAST(:old AS bigint) AS text) AND entity_type IN ('anime','episodes','translations')
"""


async def merge_pair(session, keep, old, reason):
    await session.execute(text("SET LOCAL statement_timeout = '30s'"))
    params = dict(keep=keep, old=old, reason=reason)
    rows = list(
        await session.scalars(
            select(Anime)
            .where(Anime.id.in_([keep, old]))
            .order_by(Anime.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if len(rows) != 2:
        return False
    current = await session.execute(text(COLUMNS + " WHERE a.id IN (:keep,:old)"), params)
    if not evidence(*(prepare(r) for r in current.mappings())):
        return False
    a, b = sorted(rows, key=lambda r: r.id != keep)
    for statement in MOVE.strip().split(";"):
        await session.execute(text(statement), params)
    for field in (
        *NAMES,
        "kind",
        "year",
        "season",
        "episodes_total",
        "episode_duration",
        "description",
        "poster_url",
        "released_on",
        "status",
        "genres",
        "studios",
        "info",
    ):
        setattr(a, field, combine(getattr(a, field), getattr(b, field)))
    if b.score is not None and (a.score is None or b.score_votes > a.score_votes):
        a.score, a.score_votes = b.score, b.score_votes
    a.info = {k: v for k, v in a.info.items() if k not in ("enrichment_v2", "enrichment_retry")}
    for section in await session.scalars(select(AnimeSection).where(AnimeSection.anime_id == old).with_for_update()):
        existing = await session.get(AnimeSection, (keep, section.section), with_for_update=True)
        if not existing:
            section.anime_id = keep
        else:
            newer, older = sorted((existing, section), key=lambda s: s.fetched_at, reverse=True)
            existing.data = combine(newer.data, older.data)
            existing.fetched_at = newer.fetched_at
    await session.flush()
    await session.execute(
        text(
            "INSERT INTO anime_studios SELECT :keep,studio_id FROM anime_studios "
            "WHERE anime_id=:old ON CONFLICT DO NOTHING"
        ),
        params,
    )
    # Refuse a cascade if an unexpected cross-title stream still uses a retired child.
    dangling = await session.scalar(
        text("""
        SELECT EXISTS(SELECT FROM video_sources v JOIN episodes e ON e.id=v.episode_id WHERE e.anime_id=:old)
            OR EXISTS(SELECT FROM video_sources v JOIN translations t ON t.id=v.translation_id WHERE t.anime_id=:old)
    """),
        params,
    )
    if dangling:
        raise RuntimeError(f"Refusing to delete referenced media for {old}")
    await session.delete(b)
    await session.flush()
    return True


async def reconcile(factory, apply=False, limit=None):
    async with factory() as session:
        await session.execute(text("SET LOCAL statement_timeout = '60s'"))
        pairs = list(candidates((await session.execute(text(COLUMNS))).mappings()))
    count = 0
    for keep, old, reason in pairs[:limit]:
        if not apply:
            print(f"{old} -> {keep}  {reason}")
        else:
            async with factory.begin() as session:
                if await merge_pair(session, keep, old, reason):
                    count += 1
    return len(pairs), count


async def periodic(factory):
    while True:
        try:
            total, merged = await reconcile(factory, True, 50)
            logging.info("Catalog identity candidates=%d merged=%d", total, merged)
        except Exception:
            logging.exception("Catalog reconciliation failed")
        await asyncio.sleep(900)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    engine = create_engine(get_settings())
    try:
        total, merged = await reconcile(create_session_factory(engine), args.apply)
        print(f"Candidates={total} merged={merged}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
