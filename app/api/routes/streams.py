from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import (
    PendingResponse,
    PlayersResponse,
    ResolveStreamRequest,
    ResolveStreamResponse,
    StreamsResponse,
    SubtitlesResponse,
)
from app.application import streams as service
from app.application.streams import StreamFormat
from app.application.streams import _player_items as _player_items
from app.application.streams import _select_format as _select_format
from app.core.db import get_session

router = APIRouter(tags=["Streams"], dependencies=[Depends(verify_api_key)])


@router.get(
    "/anime/{anime_id}/episodes/{number}/players",
    response_model=PlayersResponse,
    responses={202: {"model": PendingResponse}},
    summary="Плееры серии с доступными озвучками и субтитрами",
)
async def episode_players(
    request: Request,
    anime_id: int = Path(..., gt=0),
    number: int = Path(..., ge=0),
    season: int = Query(1, ge=0),
    session: AsyncSession = Depends(get_session),
) -> Any:
    return await execute_http(
        request, service.episode_players, anime_id=anime_id, number=number, season=season, session=session
    )


@router.get(
    "/anime/{anime_id}/episodes/{number}/streams",
    response_model=StreamsResponse,
    responses={202: {"model": PendingResponse}, 404: {"description": "Requested format unavailable"}},
    summary="Потоки эпизода: embed и прямые ссылки с TTL",
)
async def episode_streams(
    request: Request,
    anime_id: int = Path(..., gt=0),
    number: int = Path(..., ge=0),
    season: int = Query(1, ge=0),
    translation_id: int | None = Query(None, gt=0, description="Internal translation.id from players"),
    source: str | None = Query(None, max_length=32),
    provider: str | None = Query(
        None, max_length=40, pattern=r"\S", description="Плеер из items[].provider в /players"
    ),
    quality: int | None = Query(None, ge=0, le=4320),
    stream_format: StreamFormat | None = Query(
        None, alias="format", description="auto выбирает HLS → DASH → MP4 → embed для каждого плеера и перевода"
    ),
    session: AsyncSession = Depends(get_session),
) -> Any:
    return await execute_http(
        request,
        service.episode_streams,
        anime_id=anime_id,
        number=number,
        season=season,
        translation_id=translation_id,
        source=source,
        provider=provider,
        quality=quality,
        stream_format=stream_format,
        session=session,
    )


@router.get(
    "/anime/{anime_id}/episodes/{number}/subtitles",
    response_model=SubtitlesResponse,
    responses={202: {"model": PendingResponse}},
    summary="Russian WebVTT tracks for a release episode",
)
async def episode_subtitles(
    request: Request,
    anime_id: int = Path(..., gt=0),
    number: int = Path(..., ge=1, le=100000),
    session: AsyncSession = Depends(get_session),
) -> Any:
    return await execute_http(request, service.episode_subtitles, anime_id=anime_id, number=number, session=session)


@router.post(
    "/streams/resolve",
    response_model=ResolveStreamResponse,
    status_code=202,
    summary="Поставить задачу резолва потоков эпизода",
)
async def resolve_streams(
    request: Request,
    body: ResolveStreamRequest,
    session: AsyncSession = Depends(get_session),
) -> Any:
    return await execute_http(request, service.resolve_streams, body=body, session=session)
