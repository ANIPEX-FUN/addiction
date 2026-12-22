from __future__ import annotations

import hashlib
from typing import Any, Literal

import orjson
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import api_response, payload_with_meta
from app.api.schemas.common import (
    CatalogFiltersResponse,
    CatalogResponse,
    RandomResponse,
)
from app.api.services.freshness import (
    cache_ttl_for,
    cached_response,
    get_cached,
    local_meta,
)
from app.core.config import Settings
from app.core.db import get_session
from app.core.errors import AppError
from app.core.redis import Cache
from app.domain.refresh import parse_csv
from app.domain.repositories import catalog_anime, catalog_filters, random_anime
from app.domain.serializers import anime_list_item

router = APIRouter(prefix="/catalog", tags=["Catalog"], dependencies=[Depends(verify_api_key)])

SortKey = Literal["popular", "score", "year", "updated", "title"]


@router.get("", response_model=CatalogResponse, summary="Каталог аниме из зеркала")
async def catalog(
    request: Request,
    genres: str | None = Query(None, description="Жанры через запятую; тайтл должен содержать все"),
    types: str | None = Query(None, description="Типы (tv, movie, ...) через запятую"),
    seasons: str | None = Query(None, description="Сезоны (winter, spring, summer, autumn) через запятую"),
    year_from: int | None = Query(None, ge=1900, le=2100),
    year_to: int | None = Query(None, ge=1900, le=2100),
    sort: SortKey = Query("popular", description="Сортировка"),
    page: int = Query(1, ge=1, le=100_000),
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    if year_from is not None and year_to is not None and year_from > year_to:
        raise AppError(400, "bad_arguments", "year_from must not be greater than year_to")

    genre_list = [g.lower() for g in parse_csv(genres)]
    type_list = [t.lower() for t in parse_csv(types)]
    season_list = [s.lower() for s in parse_csv(seasons)]

    cache_params = {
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
    cache_key = f"catalog:{digest}"
    cached = await cache.get_json(cache_key)
    cached_resp = get_cached(request, cache, cached)
    if cached_resp is not None:
        return cached_resp

    items, total = await catalog_anime(
        session,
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
            "items": [anime_list_item(anime) for anime in items],
            "total": total,
            "page": page,
            "limit": limit,
        },
        meta,
    )
    ttl = cache_ttl_for("fresh", None, settings, now=None)
    await cache.set_json(cache_key, payload, ttl)
    return api_response(request, payload, meta=meta)


@router.get("/filters", response_model=CatalogFiltersResponse, summary="Справочники для фильтров каталога")
async def filters(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
) -> Any:
    cache_key = "catalog:filters"
    cached = await cache.get_json(cache_key)
    cached_resp = get_cached(request, cache, cached)
    if cached_resp is not None:
        return cached_resp

    data = await catalog_filters(session)
    meta = local_meta()
    payload = payload_with_meta(data, meta)
    return await cached_response(request, cache, cache_key, payload, meta, ttl_s=300)


@router.get("/random", response_model=RandomResponse, summary="Случайные тайтлы из зеркала")
async def random_catalog(
    request: Request,
    limit: int = Query(10, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> Any:
    items = await random_anime(session, limit)
    meta = local_meta()
    payload = payload_with_meta({"items": [anime_list_item(anime) for anime in items]}, meta)
    return api_response(request, payload, meta=meta)
