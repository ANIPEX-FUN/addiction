"""Paced catalogue enrichment. No database connection held during network I/O."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, or_, select

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.models import Anime, AnimeExternalId, AnimeSection, SourceState
from app.ingestion.mirror import merge_catalog, merge_info
from app.ingestion.profiles import from_anilist, from_shiki, save_profile
from app.workers.poster_sizes import measure_loop
from app.workers.studios import studio_loop

QUERY = """query($ids:[Int]) {Page(perPage:25){media(type:ANIME,idMal_in:$ids){id idMal title{romaji english native} synonyms description(asHtml:false) countryOfOrigin format status season seasonYear nextAiringEpisode{airingAt episode} episodes duration startDate{year month day} endDate{year month day} bannerImage coverImage{extraLarge color} genres tags{name rank isMediaSpoiler} studios(isMain:true){nodes{id name}} source siteUrl externalLinks{site url type} trailer{id site thumbnail} averageScore popularity favourites stats{scoreDistribution{amount}} relations{edges{relationType node{id idMal type title{romaji}}}} staff(perPage:20,sort:RELEVANCE){edges{role node{id name{full} image{large}}}} characters(perPage:20,sort:[ROLE,RELEVANCE]){edges{role node{id name{full} image{large}} voiceActors(language:JAPANESE){id name{full} image{large}}}}}}}"""
SHIKI = """{animes(ids:"IDS",limit:12){id malId name russian english japanese synonyms kind status rating episodes episodesAired duration score description franchise airedOn{year month day} releasedOn{year month day} poster{originalUrl} genres{name russian} studios{id name} screenshots{originalUrl x332Url} videos{id url name kind} characterRoles{rolesEn character{id name russian}} personRoles{rolesEn rolesRu person{id name russian}} related{relationKind anime{id name russian}}}}"""


async def shiki_batch(factory, client):
    now = datetime.now(UTC)
    async with factory() as session:
        state = await session.get(SourceState, "shikimori")
        if state and (not state.enabled or (state.circuit_open_until and state.circuit_open_until > now)):
            return False
        rows = (
            await session.execute(
                select(AnimeExternalId.anime_id, AnimeExternalId.external_id)
                .outerjoin(
                    AnimeSection,
                    (AnimeSection.anime_id == AnimeExternalId.anime_id) & (AnimeSection.section == "profile:shikimori"),
                )
                .where(
                    AnimeExternalId.source == "shikimori",
                    or_(AnimeSection.fetched_at.is_(None), AnimeSection.fetched_at < now - timedelta(days=14)),
                )
                .join(Anime, Anime.id == AnimeExternalId.anime_id)
                .where(func.coalesce(Anime.info["shiki_retry"].astext, "") <= now.isoformat())
                .order_by(AnimeExternalId.anime_id)
                .limit(12)
            )
        ).all()
    if not rows:
        return False
    ids = ",".join(sid for _, sid in rows if sid.isdecimal())
    result = await client.post("https://shikimori.io/api/graphql", json={"query": SHIKI.replace("IDS", ids)})
    result.raise_for_status()
    payload = result.json()
    if payload.get("errors"):
        raise ValueError("Invalid Shikimori response")
    found = {str(m["id"]): m for m in payload["data"]["animes"]}
    for aid, sid in rows:
        media = found.get(sid)
        async with factory.begin() as session:
            if not media:
                await merge_info(session, aid, {"shiki_retry": (now + timedelta(hours=12)).isoformat()})
                continue
            profile = from_shiki(media)
            refs = {"mal": media.get("malId")} if media else {}
            if not await save_profile(session, aid, "shikimori", profile, refs, now):
                await save_profile(session, aid, "shikimori", profile, fetched_at=now)
    return True


def matches(row, media):
    if row.mal:
        return str(media["idMal"]) == row.mal
    title = media.get("title") or {}
    names = {s.casefold() for s in title.values() if s}
    return (not row.year or row.year == (media.get("startDate") or {}).get("year")) and any(
        s and s.casefold() in names for s in (row.title_en, row.title_jp)
    )


async def tmdb(client, token, row):
    movie = row.kind == "movie"
    name = row.title_ru or row.title_en
    if not name or not row.year or row.kind not in ("movie", "tv"):
        return None
    response = await client.get(
        "https://api.themoviedb.org/3/search/" + ("movie" if movie else "tv"),
        headers={"Authorization": "Bearer " + token},
        params={"query": name, "language": "ru-RU", "year" if movie else "first_air_date_year": row.year},
    )
    response.raise_for_status()
    candidates = [
        x
        for x in response.json().get("results", [])
        if 16 in x.get("genre_ids", [])
        and x.get("title" if movie else "name") == name
        and (x.get("release_date" if movie else "first_air_date") or "")[:4] == str(row.year)
    ]
    if len(candidates) == 1 and candidates[0].get("poster_path"):
        return "https://image.tmdb.org/t/p/original" + candidates[0]["poster_path"]
    return None


async def batch(factory, client, token):
    def external(source):
        return (
            select(func.min(AnimeExternalId.external_id))
            .where(AnimeExternalId.anime_id == Anime.id, AnimeExternalId.source == source)
            .scalar_subquery()
        )

    now = datetime.now(UTC)
    checked = Anime.info["enrichment_v2"].astext
    async with factory() as session:
        state = await session.get(SourceState, "anilist")
        if state and (not state.enabled or (state.circuit_open_until and state.circuit_open_until > now)):
            return False
        rows = (
            await session.execute(
                select(
                    Anime.id,
                    Anime.title_en,
                    Anime.title_ru,
                    Anime.title_jp,
                    Anime.kind,
                    Anime.year,
                    external("anilist").label("ani"),
                    external("mal").label("mal"),
                    external("shikimori").label("shiki"),
                )
                .where((checked.is_(None)) | (checked < (now - timedelta(days=30)).isoformat()))
                .where(func.coalesce(Anime.info["enrichment_retry"].astext, "") <= now.isoformat())
                .order_by(Anime.id)
                .limit(25)
            )
        ).all()
    if not rows:
        return False
    found = {}
    for direct in (True, False):
        ids = {}
        for row in rows:
            value = row.ani if direct else (row.mal or row.shiki)
            if bool(row.ani) == direct and (value or "").isdecimal():
                ids[row.id] = int(value)
        if not ids:
            continue
        query = QUERY.replace("idMal_in:", "id_in:") if direct else QUERY
        response = await client.post(
            "https://graphql.anilist.co", json={"query": query, "variables": {"ids": sorted(set(ids.values()))}}
        )
        response.raise_for_status()
        body = response.json()
        if body.get("errors"):
            raise ValueError("Invalid AniList response")
        media = body["data"]["Page"]["media"]
        by_id = {x["id" if direct else "idMal"]: x for x in media}
        found.update({aid: by_id.get(value) for aid, value in ids.items()})
    for row in rows:
        item = found.get(row.id)
        if item and not row.ani and not matches(row, item):
            item = None
        profile = from_anilist(item) if item else {}
        if not any(
            profile.get(field)
            for field in ("title_en", "title_jp", "aliases", "tags", "status", "description", "genres", "poster_url")
        ):
            item = None
        poster = (item.get("coverImage") or {}).get("extraLarge") if item else None
        alternative = None
        if token and not poster:
            try:
                alternative = await tmdb(client, token, row)
            except httpx.HTTPError:
                logging.warning("TMDB unavailable for anime %s", row.id)
        async with factory.begin() as session:
            if not item:
                await merge_catalog(session, row.id, "legacy", None, None)
            if item:
                saved = await save_profile(
                    session,
                    row.id,
                    "anilist",
                    profile,
                    {"anilist": item.get("id"), "mal": item.get("idMal")},
                    now,
                )
                if not saved:
                    logging.warning("AniList profile rejected for anime %s", row.id)
                    await merge_info(session, row.id, {"enrichment_retry": (now + timedelta(hours=6)).isoformat()})
                    continue
            if alternative:
                await merge_catalog(session, row.id, "tmdb", poster=alternative)
            if item and profile.get("tags") and profile.get("status"):
                await merge_info(session, row.id, {"enrichment_v2": now.isoformat(), "enrichment_retry": ""})
            elif item:
                await merge_info(session, row.id, {"enrichment_retry": (now + timedelta(days=7)).isoformat()})
            else:
                await merge_info(session, row.id, {"enrichment_retry": (now + timedelta(hours=12)).isoformat()})
    return True


async def run_batches(factory, settings, provider):
    async with httpx.AsyncClient(timeout=25, headers={"User-Agent": settings.upstream_user_agent}) as client:
        while True:
            try:
                if provider == "shikimori":
                    more = await shiki_batch(factory, client)
                else:
                    more = await batch(factory, client, settings.tmdb_token)
                await asyncio.sleep(5 if more else 600)
            except Exception:
                logging.exception("%s catalog enrichment failed", provider)
                await asyncio.sleep(90)


async def main():
    from app.workers.deduplicate import periodic
    from app.workers.profile_archive import archive_loop

    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with asyncio.TaskGroup() as group:
            if not settings.poster_base_url:
                group.create_task(measure_loop(factory, settings, tmdb))
            group.create_task(studio_loop(factory, settings))
            group.create_task(archive_loop(factory))
            group.create_task(periodic(factory))
            for provider in ("shikimori", "anilist"):
                group.create_task(run_batches(factory, settings, provider))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
