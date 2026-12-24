"""Paced secondary lookups. A search result is not evidence of identity by itself."""

import asyncio
import logging
import re
from datetime import timedelta

from sqlalchemy import or_, select

from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId, AnimeSection, Job, SourceState
from app.ingestion.discovery import HOSTS, fetch, normalize
from app.ingestion.profiles import clean, compact, save_profile, strings
from app.ingestion.resilience import ResilientClient


def key(value):
    return re.sub(r"[\W_]+", "", (value or "").casefold().replace("ё", "е"))


def identify(source, rows, anime, ids):
    matches = {}
    names = {key(n) for n in [anime.title_ru, anime.title_en, anime.title_jp] if key(n)}
    for row in rows:
        bundle = normalize(source, row)
        if not bundle:
            continue
        fields = bundle.anime.fields
        refs = {r.source: r.external_id for r in bundle.anime.external_ids}
        if any(s in ids and ids[s] != v for s, v in refs.items()):
            continue
        exact = any(ids.get(s) == v for s, v in refs.items())
        if not exact:
            if not anime.year or anime.year != fields.get("year"):
                continue
            if anime.kind and fields.get("kind") and anime.kind != fields["kind"]:
                continue
            if not any(key(t.title) in names for t in bundle.anime.titles):
                continue
        matches[refs[source]] = (exact, row, bundle, refs)
    chosen = [v for v in matches.values() if v[0]] or list(matches.values())
    if len(chosen) != 1:
        return {}, {}
    _, row, bundle, refs = chosen[0]
    profile = compact(bundle.anime.fields)
    profile["aliases"] = strings(t.title for t in bundle.anime.titles)
    if source == "jikan":
        profile.update(
            language="en",
            description=clean(row.get("synopsis")),
            score=row.get("score"),
            votes=row.get("scored_by"),
            source_material=row.get("source"),
            episodes_total=row.get("episodes"),
            popularity=row.get("popularity"),
            favorites=row.get("favorites"),
            genres=strings(x.get("name") for x in row.get("genres") or []),
            studios=strings(x.get("name") for x in row.get("studios") or []),
        )
    if source in ("anixart", "dreamcast"):
        duration = str(row.get("duration") or "")
        episodes = str(row.get("episodes_total") or row.get("series") or "")
        genres = row.get("genres")
        profile.update(
            language="ru",
            description=clean(row.get("description")),
            episode_duration=int(duration) if duration.isdecimal() else None,
            episodes_total=int(episodes) if episodes.isdecimal() else None,
            genres=strings(genres.split(",") if isinstance(genres, str) else genres),
            studios=strings(row.get("studio")),
            directors=strings(row.get("director")),
            country=row.get("country") if isinstance(row.get("country"), str) else None,
            score=row.get("grade") or row.get("rating"),
            votes=row.get("vote_count"),
        )
    if source == "anilib":
        profile.update(
            age_rating=row["ageRestriction"].get("label") if isinstance(row.get("ageRestriction"), dict) else None,
            score=row["rating"].get("average") if isinstance(row.get("rating"), dict) else None,
        )
    return compact(profile), refs


async def lookup_one(context, client, cursor):
    source = context.source
    now = utcnow()
    section = "profile:" + source
    async with context.session_factory() as session:
        state = await session.get(SourceState, source)
        if not state or not state.enabled or (state.circuit_open_until and state.circuit_open_until > now):
            return 300
        if await session.scalar(
            select(Job.id).where(Job.source == source, Job.state.in_(("queued", "running"))).limit(1)
        ):
            return 10
        stmt = (
            select(Anime.id, Anime.year, Anime.title_ru, Anime.title_en, Anime.title_jp, Anime.kind)
            .outerjoin(AnimeSection, (AnimeSection.anime_id == Anime.id) & (AnimeSection.section == section))
            .where(or_(AnimeSection.fetched_at.is_(None), AnimeSection.fetched_at < now - timedelta(days=30)))
        )
        if source == "jikan":
            stmt = stmt.where(Anime.id.in_(select(AnimeExternalId.anime_id).where(AnimeExternalId.source == "mal")))
        elif source == "anilist":
            stmt = stmt.where(
                ~select(AnimeExternalId.anime_id)
                .where(AnimeExternalId.anime_id == Anime.id, AnimeExternalId.source.in_(("mal", "shikimori")))
                .exists()
            )
        anime = (await session.execute(stmt.where(Anime.id > cursor[source]).order_by(Anime.id).limit(1))).first()
        if not anime:
            cursor[source] = 0
            return 600
        cursor[source] = anime.id
        ids = dict(
            (
                await session.execute(
                    select(AnimeExternalId.source, AnimeExternalId.external_id).where(
                        AnimeExternalId.anime_id == anime.id
                    )
                )
            ).all()
        )
    name = (anime.title_en or anime.title_ru) if source == "anilist" else (anime.title_ru or anime.title_en)
    rows = []
    if source == "jikan" and ids["mal"].isdecimal():
        result = await client.request_json("GET", f"/v4/anime/{int(ids['mal'])}/full", operation="anime.metadata")
        rows = [result.payload["data"]]
    elif name and (anime.year or source in ids):
        rows = await fetch(client, source, name, context.settings.anilib_token)
    data, refs = identify(source, rows, anime, ids)
    async with context.session_factory.begin() as session:
        if not await save_profile(session, anime.id, source, data, refs, now):
            refs = {}
            await save_profile(session, anime.id, source, {}, fetched_at=now)
        if source == "anilist" and refs.get("mal"):
            # A newly confirmed MAL ID enables the richer batched AniList query.
            from sqlalchemy import update

            await session.execute(
                update(Anime)
                .where(Anime.id == anime.id)
                .values(info=Anime.info.op("-")("enrichment_v2"), updated_at=Anime.updated_at)
            )
    return 10 if rows else 3


async def lookup_loop(context):
    if context.source == "anilib" and not context.settings.anilib_token:
        return
    async with ResilientClient(
        source=context.source,
        base_url=context.settings.jikan_base_url if context.source == "jikan" else HOSTS[context.source],
        settings=context.settings,
        session_factory=context.session_factory,
        transport=context.transport,
    ) as client:
        cursor = {context.source: 0}
        while True:
            try:
                delay = await lookup_one(context, client, cursor)
            except Exception as exc:
                logging.warning("Metadata lookup failed for %s (%s)", context.source, type(exc).__name__)
                delay = 180
            await asyncio.sleep(delay)
