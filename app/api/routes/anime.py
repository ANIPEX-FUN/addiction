from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import AnimeEnvelope, EpisodeListResponse, TranslationListResponse
from app.application import anime as service
from app.core.config import Settings
from app.core.db import get_session
from app.core.redis import Cache

router = APIRouter(prefix="/anime", tags=["Anime"], dependencies=[Depends(verify_api_key)])


@router.get(
    "/by-external/{source}/{external_id}",
    response_model=AnimeEnvelope,
    summary="Карточка аниме по идентификатору источника",
)
async def anime_by_external(
    request: Request,
    background: BackgroundTasks,
    source: str = Path(..., min_length=2, max_length=32),
    external_id: str = Path(..., min_length=1, max_length=512),
    session: AsyncSession = Depends(get_session, scope="function"),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request,
        service.anime_by_external,
        background=background,
        source=source,
        external_id=external_id,
        session=session,
        cache=cache,
        settings=settings,
    )


@router.get("/{anime_ref}/metadata", summary="Метаданные по источникам")
async def title_metadata(
    request: Request, anime_ref: str, session: AsyncSession = Depends(get_session, scope="function")
):
    return await execute_http(request, service.title_metadata, anime_ref=anime_ref, session=session)


@router.get("/{anime_ref}", response_model=AnimeEnvelope, summary="Карточка аниме")
async def anime_detail_view(
    request: Request,
    background: BackgroundTasks,
    anime_ref: str = Path(..., min_length=1, max_length=255),
    session: AsyncSession = Depends(get_session, scope="function"),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request,
        service.anime_detail_view,
        background=background,
        anime_ref=anime_ref,
        session=session,
        cache=cache,
        settings=settings,
    )


@router.get(
    "/{anime_id}/episodes",
    response_model=EpisodeListResponse,
    summary="Эпизоды аниме",
)
async def anime_episodes(
    request: Request,
    background: BackgroundTasks,
    anime_id: int = Path(..., gt=0),
    season: int | None = Query(None, ge=0),
    session: AsyncSession = Depends(get_session, scope="function"),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request,
        service.anime_episodes,
        background=background,
        anime_id=anime_id,
        season=season,
        session=session,
        cache=cache,
        settings=settings,
    )


@router.get(
    "/{anime_id}/translations",
    response_model=TranslationListResponse,
    summary="Озвучки и субтитры аниме",
)
async def anime_translations(
    request: Request,
    anime_id: int = Path(..., gt=0),
    session: AsyncSession = Depends(get_session, scope="function"),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request, service.anime_translations, anime_id=anime_id, session=session, cache=cache, settings=settings
    )
