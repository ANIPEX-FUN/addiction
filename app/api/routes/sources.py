from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_cache, verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import SourcesResponse
from app.application import sources as service
from app.core.db import get_session
from app.core.redis import Cache

router = APIRouter(tags=["Sources"], dependencies=[Depends(verify_api_key)])


@router.get("/sources", response_model=SourcesResponse, summary="Состояние источников и очередей")
async def sources(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
) -> Any:
    return await execute_http(request, service.sources, session=session, cache=cache)
