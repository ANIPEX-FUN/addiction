from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import (
    CatalogFiltersResponse,
    CatalogResponse,
    RandomResponse,
)
from app.application import catalog as service
from app.application.catalog import SortKey
from app.core.config import Settings
from app.core.db import get_session
from app.core.redis import Cache

router = APIRouter(prefix="/catalog", tags=["Catalog"], dependencies=[Depends(verify_api_key)])


@router.get("", response_model=CatalogResponse, summary="Каталог аниме")
async def catalog(
    request: Request,
    genres: str | None = Query(None, description="Жанры через запятую; тайтл должен содержать все"),
    types: str | None = Query(None, description="Типы (tv, movie, ...) через запятую"),
    seasons: str | None = Query(None, description="Сезоны (winter, spring, summer, autumn) через запятую"),
    year_from: int | None = Query(None, ge=1900, le=2100),
    year_to: int | None = Query(None, ge=1900, le=2100),
    status: str | None = Query(None, max_length=40),
    country: str | None = Query(None, max_length=100),
    rating: str | None = Query(None, max_length=40),
    score_min: float | None = Query(None, ge=0, le=10),
    score_max: float | None = Query(None, ge=0, le=10),
    episodes_min: int | None = Query(None, ge=0, le=100000),
    episodes_max: int | None = Query(None, ge=0, le=100000),
    studio: str | None = Query(None, max_length=150),
    translation: str | None = Query(None, max_length=150),
    has_video: bool | None = None,
    exclude_genres: str | None = Query(None, max_length=500),
    sort: SortKey = Query("popular", description="Сортировка"),
    page: int = Query(1, ge=1, le=100_000),
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request,
        service.catalog,
        genres=genres,
        types=types,
        seasons=seasons,
        year_from=year_from,
        year_to=year_to,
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
        exclude_genres=exclude_genres,
        sort=sort,
        page=page,
        limit=limit,
        session=session,
        cache=cache,
        settings=settings,
    )


@router.get("/filters", response_model=CatalogFiltersResponse, summary="Справочники для фильтров каталога")
async def filters(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
) -> Any:
    return await execute_http(request, service.filters, session=session, cache=cache)


@router.get("/random", response_model=RandomResponse, summary="Случайные тайтлы")
async def random_catalog(
    request: Request,
    limit: int = Query(10, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> Any:
    return await execute_http(request, service.random_catalog, limit=limit, session=session)
