"""Replay only public title metadata from already fetched detail responses."""

import asyncio
import json
import logging
from urllib.parse import urlsplit

from sqlalchemy import select, tuple_
from sqlalchemy.exc import OperationalError

from app.domain.models import AnimeExternalId, RawSnapshot
from app.ingestion.adapters import aniliberty, animego, kodik
from app.ingestion.profiles import SCALARS, clean, compact, save_profile, strings

OPERATIONS = (("kodik", "detail"), ("aniliberty", "anime.release"), ("animego", "detail"))


def parse(source, payload, url):
    if source == "animego":
        match = animego.PATH.fullmatch(urlsplit(url or "").path)
        if not match:
            return
        doc = animego.soup(payload)
        for script in doc.select('script[type="application/ld+json"]'):
            try:
                item = json.loads(script.get_text())
            except ValueError:
                continue
            if not isinstance(item, dict) or item.get("@type") not in ("Movie", "TVSeries", "TVSeason", "CreativeWork"):
                continue
            year = str(item.get("datePublished") or "")[:4]
            alt = strings(item.get("alternateName"))
            yield (
                match[1],
                compact(
                    dict(
                        title_ru=clean(item.get("name")),
                        title_en=alt[0] if alt else None,
                        aliases=alt,
                        kind={"Movie": "movie", "TVSeries": "tv"}.get(item.get("@type")),
                        year=int(year) if year.isdecimal() else None,
                        poster_url=item.get("image") if isinstance(item.get("image"), str) else None,
                        genres=strings(item.get("genre")),
                        description=clean(item.get("description")),
                        language="ru",
                    )
                ),
            )
            return
    elif source == "aniliberty":
        normalized = aniliberty.normalize_release(payload).anime
        f = normalized.fields
        info = f.get("info") or {}
        yield (
            str(payload["id"]),
            compact(
                dict(
                    **{k: f.get(k) for k in (*SCALARS, "genres", "poster_url")},
                    aliases=strings(t.title for t in normalized.titles),
                    language="ru",
                    backdrop_url=info.get("backdrop_url"),
                    score=info.get("score_aniliberty"),
                    votes=info.get("votes_aniliberty"),
                    dubbing_team=[
                        dict(name=p["nickname"], role=(p.get("role") or {}).get("description"))
                        for p in payload.get("members") or []
                        if p.get("nickname")
                    ],
                )
            ),
        )
    elif source == "kodik":
        seen = set()
        for row in payload.get("results", []):
            data = row.get("material_data") or {}
            group = row.get("shikimori_id") or row.get("id")
            if not data or group in seen or not row.get("id"):
                continue
            seen.add(group)
            f = kodik.normalize({"results": [row]})[0].anime.fields
            yield (
                str(row["id"]),
                compact(
                    dict(
                        **{
                            k: f.get(k)
                            for k in (*SCALARS, "genres", "studios", "poster_url")
                            if k not in ("episode_duration", "description")
                        },
                        language="ru",
                        description=clean(f.get("description") or data.get("description")),
                        episode_duration=kodik.clean_int(data.get("duration")),
                        aliases=strings(
                            s
                            for key in ("other_titles", "other_titles_en", "other_titles_jp")
                            for s in strings(data.get(key))
                        ),
                        country=(data.get("countries") or [None])[0],
                        directors=strings(data.get("directors")),
                        actors=strings(data.get("actors")),
                        minimum_age=data.get("minimal_age"),
                        rating=data.get("rating_mpaa"),
                        imdb_score=data.get("imdb_rating"),
                        imdb_votes=data.get("imdb_votes"),
                        kinopoisk_score=data.get("kinopoisk_rating"),
                        kinopoisk_votes=data.get("kinopoisk_votes"),
                        screenshots=[
                            {"original": u}
                            for u in data.get("screenshots") or []
                            if isinstance(u, str) and u.startswith("https://")
                        ],
                    )
                ),
            )


async def replay(factory, low, high):
    async with factory() as session:
        rows = (
            await session.execute(
                select(
                    RawSnapshot.id,
                    RawSnapshot.source,
                    RawSnapshot.payload,
                    RawSnapshot.source_url,
                    RawSnapshot.fetched_at,
                )
                .where(
                    RawSnapshot.id > low,
                    RawSnapshot.id <= high,
                    tuple_(RawSnapshot.source, RawSnapshot.operation).in_(OPERATIONS),
                )
                .order_by(RawSnapshot.id.desc())
                .limit(20)
            )
        ).all()
    for row in rows:
        try:
            records = await asyncio.to_thread(list, parse(row.source, row.payload, row.source_url))
            for external, data in records:
                async with factory.begin() as session:
                    aid = await session.scalar(
                        select(AnimeExternalId.anime_id).where(
                            AnimeExternalId.source == row.source, AnimeExternalId.external_id == external
                        )
                    )
                    if aid:
                        await save_profile(session, aid, row.source, data, fetched_at=row.fetched_at)
                # Avoid bursts of concurrent writes with the live ingestion workers.
                await asyncio.sleep(0.15)
        except OperationalError:
            # Retry this page after transient database failures, including lock timeouts.
            raise
        except Exception as exc:
            logging.warning("Skipped metadata snapshot %s (%s)", row.id, type(exc).__name__)
    return rows[-1].id - 1 if rows else None


async def archive_loop(factory):
    low = 0
    while True:
        try:
            async with factory() as session:
                high = await session.scalar(select(RawSnapshot.id).order_by(RawSnapshot.id.desc()).limit(1)) or 0
            cursor = high
            while cursor and cursor > low:
                try:
                    cursor = await replay(factory, low, cursor)
                except OperationalError:
                    logging.warning("Database unavailable during archive replay, retrying page")
                    await asyncio.sleep(60)
                    continue
                await asyncio.sleep(1)
            # Recheck an overlap for concurrent transactions committing out of order.
            low = max(0, high - 100)
            await asyncio.sleep(300)
        except Exception:
            logging.exception("Metadata replay failed")
            await asyncio.sleep(60)
