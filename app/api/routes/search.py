from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import SearchResponse
from app.application import search as service
from app.core.config import Settings
from app.core.db import get_session
from app.core.redis import Cache

router = APIRouter(prefix="/search", tags=["Search"], dependencies=[Depends(verify_api_key)])


@router.get("", response_model=SearchResponse, summary="Поиск по каталогу аниме")
async def search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=100, description="Название аниме или его часть"),
    limit: int = Query(20, ge=1, le=100),
    expand: bool = False,
    offset: int = Query(0, ge=0, le=1_000_000),
    kind: str | None = Query(None, max_length=32),
    status: str | None = Query(None, max_length=32),
    year: int | None = Query(None, ge=1900, le=2100),
    source: str | None = Query(None, max_length=32),
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    return await execute_http(
        request,
        service.search,
        q=q,
        limit=limit,
        expand=expand,
        offset=offset,
        kind=kind,
        status=status,
        year=year,
        source=source,
        session=session,
        cache=cache,
        settings=settings,
    )
