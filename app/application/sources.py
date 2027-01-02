from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.application import Call, Result, api_response
from app.application.freshness import local_meta
from app.core.redis import Cache
from app.domain.freshness import utcnow
from app.domain.repositories import get_source_states
from app.domain.serializers import source_out
from app.workers.queue import get_queue_stats


async def sources(*, request: Call, session: AsyncSession, cache: Cache) -> Result:
    states = await get_source_states(session)
    queue_stats = await get_queue_stats(session)
    now = utcnow()
    redis_ok = await cache.ping()
    items = [source_out(state, now=now, queue=queue_stats.get(state.source)) for state in states]
    meta = local_meta()
    payload = {"items": items, "redis_available": redis_ok, "meta": meta.model_dump()}
    return api_response(request, payload, meta=meta)
