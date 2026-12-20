from __future__ import annotations

import hashlib
from typing import Any

import orjson
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import api_response, payload_with_meta
from app.api.schemas.common import SearchResponse
from app.api.services.freshness import (
    cache_ttl_for,
    get_cached,
    local_meta,
    try_enqueue_refresh,
)
from app.core.config import Settings
from app.core.db import get_session
from app.core.errors import AppError
from app.core.redis import Cache
from app.domain.models import SourceState
from app.domain.refresh import REMOTE_SEARCH_SOURCES
from app.domain.repositories import search_anime
from app.domain.serializers import list_items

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
    query = q.strip()
    if not query:
        raise AppError(400, "bad_arguments", "Query parameter 'q' must not be blank")
    source_norm = source.strip().lower() if source else None
    kind_norm = kind.strip().lower() if kind else None
    status_norm = status.strip().lower() if status else None

    cache_params = {
        "q": query.lower(),
        "limit": limit,
        "offset": offset,
        "expand": expand,
        "kind": kind_norm,
        "status": status_norm,
        "year": year,
        "source": source_norm,
    }
    key_digest = hashlib.sha256(orjson.dumps(cache_params, option=orjson.OPT_SORT_KEYS)).hexdigest()[:24]
    cache_key = f"search:v5:{key_digest}"
    cached = await cache.get_json(cache_key, scope=request.scope)
    cached_response = get_cached(request, cache, cached)
    if cached_response is not None:
        return cached_response

    async def load():
        items, total = await search_anime(
            session,
            q=query,
            limit=limit,
            offset=offset,
            kind=kind_norm,
            status=status_norm,
            year=year,
            source=source_norm,
        )
        job_id: int | None = None
        refresh_queued = False
        discover = not total or (expand and total < 10 and len(query) >= 4)
        cooldown = f"discovery:{key_digest}"
        if (
            discover
            and not offset
            and (not source_norm or source_norm in REMOTE_SEARCH_SOURCES)
            and not await cache.get_json(cooldown)
        ):
            targets = (
                (source_norm,)
                if source_norm
                else ("shikimori", *(s for s in REMOTE_SEARCH_SOURCES if s != "shikimori"))
            )
            if not source_norm and len(query) < 3:
                targets = ("shikimori",)
            active = set(
                await session.scalars(
                    select(SourceState.source).where(
                        SourceState.source.in_(targets),
                        SourceState.enabled,
                        or_(SourceState.circuit_open_until.is_(None), SourceState.circuit_open_until <= func.now()),
                        or_(SourceState.source != "kodik", SourceState.token_checked_at.is_not(None)),
                    )
                )
            )
            job_payload = {
                "query": query,
                "filters": {
                    "kind": kind_norm,
                    "status": status_norm,
                    "year": year,
                    "source": source_norm,
                },
            }
            for remote_source in targets:
                if remote_source not in active:
                    continue
                queued = await try_enqueue_refresh(
                    session,
                    kind="remote_search",
                    source=remote_source,
                    payload=job_payload,
                    max_queue_depth=settings.scheduler_max_queue_depth,
                )
                job_id = job_id or queued
            refresh_queued = job_id is not None
            if refresh_queued and expand:
                await cache.set_json(cooldown, {"queued": True}, 300)

        meta = local_meta(job_id=job_id, refresh_queued=refresh_queued)
        payload = payload_with_meta(
            {
                "items": await list_items(session, items, include_short_description=True),
                "total": total,
                "limit": limit,
                "offset": offset,
            },
            meta,
        )
        if total > 0 and not refresh_queued:
            ttl = cache_ttl_for("fresh", None, settings, now=None)
            await cache.set_json(cache_key, payload, min(ttl, 10) if discover else ttl)
        return payload

    payload = await cache.coalesce(cache_key, load)
    return api_response(request, payload, meta=payload["meta"])
