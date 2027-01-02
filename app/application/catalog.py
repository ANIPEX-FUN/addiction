from __future__ import annotations

import hashlib
import time
from typing import Literal

import orjson
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import Call, Result, api_response, payload_with_meta
from app.application.freshness import (
    cached_response,
    get_cached,
    local_meta,
    share_miss,
)
from app.core.config import Settings
from app.core.errors import AppError
from app.core.redis import Cache
from app.domain.refresh import parse_csv
from app.domain.repositories import catalog_anime, catalog_filters, random_anime
from app.domain.serializers import list_items

SortKey = Literal["popular", "score", "year", "updated", "title"]


async def catalog(
    *,
    request: Call,
    genres: str | None = Field(None, description="Жанры через запятую; тайтл должен содержать все"),
    types: str | None = Field(None, description="Типы (tv, movie, ...) через запятую"),
    seasons: str | None = Field(None, description="Сезоны (winter, spring, summer, autumn) через запятую"),
    year_from: int | None = Field(None, ge=1900, le=2100),
    year_to: int | None = Field(None, ge=1900, le=2100),
    status: str | None = Field(None, max_length=40),
    country: str | None = Field(None, max_length=100),
    rating: str | None = Field(None, max_length=40),
    score_min: float | None = Field(None, ge=0, le=10),
    score_max: float | None = Field(None, ge=0, le=10),
    episodes_min: int | None = Field(None, ge=0, le=100000),
    episodes_max: int | None = Field(None, ge=0, le=100000),
    studio: str | None = Field(None, max_length=150),
    translation: str | None = Field(None, max_length=150),
    has_video: bool | None = None,
    exclude_genres: str | None = Field(None, max_length=500),
    sort: SortKey = Field("popular", description="Сортировка"),
    page: int = Field(1, ge=1, le=100000),
    limit: int = Field(20, ge=1, le=100),
    session: AsyncSession,
    cache: Cache,
    settings: Settings,
) -> Result:
    if year_from is not None and year_to is not None and year_from > year_to:
        raise AppError(400, "bad_arguments", "year_from must not be greater than year_to")

    genre_list = [g.lower() for g in parse_csv(genres)]
    type_list = [t.lower() for t in parse_csv(types)]
    season_list = [s.lower() for s in parse_csv(seasons)]

    for low, high in ((score_min, score_max), (episodes_min, episodes_max)):
        if low is not None and high is not None and low > high:
            raise AppError(400, "bad_arguments", "Minimum exceeds maximum")
    extra = dict(
        status=status,
        country=country,
        rating=rating,
        score_min=score_min,
        score_max=score_max,
        episodes_min=episodes_min,
        episodes_max=episodes_max,
        studio=studio,
        translation=translation,
        has_video=has_video,
        exclude_genres=parse_csv(exclude_genres),
    )
    cache_params = {
        **extra,
        "genres": sorted(genre_list),
        "types": sorted(type_list),
        "seasons": sorted(season_list),
        "year_from": year_from,
        "year_to": year_to,
        "sort": sort,
        "page": page,
        "limit": limit,
    }
    digest = hashlib.sha256(orjson.dumps(cache_params, option=orjson.OPT_SORT_KEYS)).hexdigest()[:24]
    cache_key = f"catalog:v6:{digest}"
    cached = await cache.get_json(cache_key, scope=request.scope)
    if has_video is not None:
        # Check absolute time as well as Redis TTL. A delayed write must not
        # carry a page past the first possible video availability transition.
        cached = (
            cached.get("page_data")
            if isinstance(cached, dict)
            and isinstance(cached.get("until"), (float, int))
            and cached["until"] > time.time()
            else None
        )
    cached_resp = get_cached(request, cache, cached)
    if cached_resp is not None:
        return cached_resp

    async def load():
        if has_video is None:
            shared = get_cached(request, cache, await cache.wait_for_fill(cache_key, request.scope))
            if shared is not None:
                return shared
        else:
            until = await session.scalar(
                text("""
                SELECT extract(epoch FROM least(now() + interval '2 seconds',
                  (SELECT min(video_until) FROM title_stats
                   WHERE video_until > now())))::double precision
            """)
            )
        items, total = await catalog_anime(
            session,
            **extra,
            genres=genre_list,
            types=type_list,
            seasons=season_list,
            year_from=year_from,
            year_to=year_to,
            sort=sort,
            page=page,
            limit=limit,
        )
        meta = local_meta()
        payload = payload_with_meta(
            {
                "items": await list_items(session, items, include_short_description=True),
                "total": total,
                "page": page,
                "limit": limit,
            },
            meta,
        )
        await session.commit()
        ttl = min(60, settings.cache_max_ttl_s)
        if has_video is None:
            await cache.set_json(cache_key, payload, ttl)
        elif until > time.time():
            await cache.set_json(cache_key, {"until": until, "page_data": payload}, min(ttl, 2))
        return api_response(request, payload, meta=meta)

    return await share_miss(request, cache, cache_key, load)


async def filters(*, request: Call, session: AsyncSession, cache: Cache) -> Result:
    cache_key = "catalog:v4:filters"
    cached = await cache.get_json(cache_key)
    cached_resp = get_cached(request, cache, cached)
    if cached_resp is not None:
        return cached_resp

    data = await catalog_filters(session)
    meta = local_meta()
    payload = payload_with_meta(data, meta)
    return await cached_response(request, cache, cache_key, payload, meta, ttl_s=300)


async def random_catalog(*, request: Call, limit: int = Field(10, ge=1, le=100), session: AsyncSession) -> Result:
    items = await random_anime(session, limit)
    meta = local_meta()
    payload = payload_with_meta({"items": await list_items(session, items)}, meta)
    return api_response(request, payload, meta=meta)
