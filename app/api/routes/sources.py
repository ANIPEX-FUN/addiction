from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_cache, verify_api_key
from app.api.responses import api_response
from app.api.schemas.common import SourcesResponse
from app.api.services.freshness import local_meta
from app.core.db import get_session
from app.core.redis import Cache
from app.domain.freshness import utcnow
from app.domain.repositories import get_source_states
from app.domain.serializers import source_out
from app.workers.queue import get_queue_stats

router = APIRouter(tags=["Sources"], dependencies=[Depends(verify_api_key)])


@router.get("/sources", response_model=SourcesResponse, summary="Состояние источников и очередей")
async def sources(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
) -> Any:
    states = await get_source_states(session)
    queue_stats = await get_queue_stats(session)
    now = utcnow()
    redis_ok = await cache.ping()
    items = [source_out(state, now=now, queue=queue_stats.get(state.source)) for state in states]
    meta = local_meta()
    payload = {"items": items, "redis_available": redis_ok, "meta": meta.model_dump()}
    return api_response(request, payload, meta=meta)
