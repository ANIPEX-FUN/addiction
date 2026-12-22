"""Measure bounded image headers on known CDNs outside database transactions."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageFile
from sqlalchemy import func, select

from app.domain.models import Anime, AnimeExternalId
from app.domain.posters import candidates
from app.ingestion.mirror import merge_catalog, merge_info

HOSTS = {
    "shikimori.io",
    "shikimori.one",
    "s4.anilist.co",
    "img.animego.me",
    "image.tmdb.org",
    "cdn.myanimelist.net",
    "aniliberty.top",
}


async def dimensions(client, url):
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in HOSTS:
            return
        parser = ImageFile.Parser()
        async with client.stream("GET", url, follow_redirects=False) as r:
            r.raise_for_status()
            async for chunk in r.aiter_bytes(8192):
                parser.feed(chunk)
                if parser.image:
                    return list(parser.image.size)
                if len(parser.data or b"") >= 131072:
                    break
    except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError):
        return


async def measure_batch(factory, client, token, tmdb):
    checked = Anime.info["poster_checked"].astext
    now = datetime.now(UTC)
    shiki = (
        select(func.min(AnimeExternalId.external_id))
        .where(AnimeExternalId.anime_id == Anime.id, AnimeExternalId.source == "shikimori")
        .scalar_subquery()
    )
    async with factory() as session:
        rows = (
            await session.execute(
                select(Anime, shiki)
                .where(checked.is_(None) | (checked < (now - timedelta(days=30)).isoformat()))
                .order_by(Anime.id)
                .limit(20)
            )
        ).all()
    if not rows:
        return False
    limit = asyncio.Semaphore(4)

    async def measure(url):
        async with limit:
            return await dimensions(client, url)

    urls = {u for row, _ in rows for u in candidates(row.info, row.poster_url)}
    sizes = dict(zip(urls, await asyncio.gather(*(measure(u) for u in urls)), strict=True))

    def small(row):
        return not any(
            s and s[0] >= 400 and s[1] >= s[0] for s in (sizes[u] for u in candidates(row.info, row.poster_url))
        )

    ids = {sid for row, sid in rows if sid and sid.isdecimal() and small(row)}
    originals = {}
    if ids:
        query = '{animes(limit: 20, ids: "' + ",".join(sorted(ids)) + '"){id poster{originalUrl}}}'
        try:
            r = await client.post("https://shikimori.io/api/graphql", json={"query": query})
            r.raise_for_status()
            originals = {str(x["id"]): (x.get("poster") or {}).get("originalUrl") for x in r.json()["data"]["animes"]}
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            logging.warning("Shikimori poster lookup unavailable")

    async def update(row, sid):
        measured = {u: sizes[u] for u in candidates(row.info, row.poster_url) if sizes[u]}
        additions = {}

        async def add(source, url):
            if url and url not in measured and (size := await measure(url)):
                measured[url] = size
                additions[source] = url

        if small(row):
            await add("shikimori_hd", originals.get(sid))
            if token and not any(w >= 400 and h >= w for w, h in measured.values()):
                try:
                    async with limit:
                        alternative = await tmdb(client, token, row)
                    await add("tmdb", alternative)
                except httpx.HTTPError:
                    logging.warning("TMDB poster lookup unavailable for %s", row.id)
        async with limit, factory.begin() as session:
            await merge_info(session, row.id, {"poster_sizes": measured, "poster_checked": now.isoformat()})
            for source, url in additions.items():
                await merge_catalog(session, row.id, source, poster=url)
            if not additions:
                await merge_catalog(session, row.id, "legacy")

    await asyncio.gather(*(update(row, sid) for row, sid in rows))
    return True


async def measure_loop(factory, settings, tmdb):
    async with httpx.AsyncClient(timeout=8, headers={"User-Agent": settings.upstream_user_agent}) as client:
        while True:
            try:
                more = await measure_batch(factory, client, settings.tmdb_token, tmdb)
                await asyncio.sleep(3 if more else 600)
            except Exception:
                logging.exception("Poster measurement failed")
                await asyncio.sleep(60)
