"""Reconcile catalog rows with saved profiles. Preview by default, persist with --apply."""

import argparse
import asyncio
from collections import Counter

from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.airing import PRIORITY, apply_airing
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeSection


async def repair(factory, persist=False):
    today = utcnow().date()
    counts = Counter()
    cursor = 0
    async with factory() as session:
        end = await session.scalar(select(func.max(Anime.id))) or 0
    while cursor < end:
        async with factory.begin() as session:
            stmt = (
                select(Anime.id, Anime.year, Anime.status, Anime.released_on, Anime.info)
                .where(Anime.id > cursor, Anime.id <= end)
                .order_by(Anime.id)
                .limit(100)
            )
            rows = (await session.execute(stmt.with_for_update() if persist else stmt)).all()
            if not rows:
                break
            cursor = rows[-1].id
            fields = ("year", "aired_on", "released_on", "status")
            profiles = {}
            for p in await session.execute(
                select(
                    AnimeSection.anime_id, AnimeSection.section, *(AnimeSection.data[k].label(k) for k in fields)
                ).where(
                    AnimeSection.anime_id.in_([r.id for r in rows]),
                    AnimeSection.section.in_(["profile:" + s for s in PRIORITY]),
                )
            ):
                source = p.section.split(":")[1]
                data = {k: getattr(p, k) for k in fields}
                if source == "aniliberty":
                    # Old snapshots inferred completion from two false flags. Do not replay that inference.
                    if (data["year"] or 0) > today.year and data["status"] != "anons":
                        counts["liberty_profiles"] += 1
                        if persist:
                            record = await session.get(AnimeSection, (p.anime_id, p.section))
                            record.data = {**record.data, "status": "anons"}
                    continue
                profiles.setdefault(p.anime_id, {})[source] = data
            for r in rows:
                anime = Anime(year=r.year, status=r.status, info=r.info, released_on=r.released_on)
                sources = profiles.get(r.id, {})
                # Don't replay an old snapshot over a field already refreshed by a live worker.
                owners = r.info.get("airing_sources", {})
                for source in sorted(sources, key=PRIORITY.get, reverse=True):
                    data = {k: v for k, v in sources[source].items() if owners.get(k) != source}
                    apply_airing(anime, source, data, today)
                apply_airing(anime, "", {}, today)
                changes = {}
                for key in ("year", "status", "released_on", "info"):
                    if getattr(anime, key) != getattr(r, key):
                        changes[key] = getattr(anime, key)
                        counts[key] += 1
                if changes:
                    if persist:
                        await session.execute(
                            update(Anime).where(Anime.id == r.id).values(**changes, updated_at=Anime.updated_at)
                        )
                    counts["rows"] += 1
        await asyncio.sleep(0.05)
    return dict(counts)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    engine = create_engine(get_settings())
    try:
        print(await repair(create_session_factory(engine), args.apply))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
