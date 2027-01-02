from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import ScheduleResponse, SeasonResponse, UpdatesResponse
from app.application import schedule as service
from app.core.config import Settings
from app.core.db import get_session
from app.core.redis import Cache

router = APIRouter(tags=["Schedule & Updates"], dependencies=[Depends(verify_api_key)])


@router.get("/schedule", response_model=ScheduleResponse, summary="Расписание выхода эпизодов")
async def schedule(
    request: Request,
    from_: datetime | None = Query(None, alias="from", description="Начало периода (ISO 8601)"),
    to: datetime | None = Query(None, description="Конец периода (ISO 8601)"),
    source: str | None = Query(None, max_length=32),
    release_type: Literal["original", "dub"] | None = None,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request,
        service.schedule,
        from_=from_,
        to=to,
        source=source,
        release_type=release_type,
        session=session,
        cache=cache,
        settings=settings,
    )


@router.get("/updates", response_model=UpdatesResponse, summary="Последние обновления озвучек")
async def updates(
    request: Request,
    source: str | None = Query(None, max_length=32),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request, service.updates, source=source, limit=limit, session=session, cache=cache, settings=settings
    )


@router.get("/season/current", response_model=SeasonResponse, summary="Текущий сезон аниме")
async def season_current(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(request, service.season_current, session=session, cache=cache, settings=settings)
