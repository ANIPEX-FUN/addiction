from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.schemas.common import ScheduleResponse, SeasonResponse, UpdatesResponse
from app.api.services.freshness import (
    cache_ttl_for,
    cached_response,
    enqueue_refresh,
    get_cached,
    make_meta,
    pending_response,
    share_miss,
    try_enqueue_refresh,
)
from app.core.config import Settings
from app.core.db import get_session
from app.core.errors import AppError
from app.core.redis import Cache
from app.domain.freshness import assess_freshness, ensure_utc, get_freshness, utcnow
from app.domain.refresh import SYNC_SCHEDULE_SOURCES, pick_source
from app.domain.repositories import get_schedule, get_updates, season_anime
from app.domain.schedule import unscheduled_premieres
from app.domain.season import current_season
from app.domain.serializers import list_items, schedule_out, update_out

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
    now = utcnow().replace(second=0, microsecond=0)
    start = ensure_utc(from_) if from_ is not None else now - timedelta(hours=6)
    end = ensure_utc(to) if to is not None else now + timedelta(days=14)
    if end <= start:
        raise AppError(400, "bad_arguments", "Parameter 'to' must be later than 'from'")
    if end - start > timedelta(days=31):
        raise AppError(400, "bad_arguments", "Schedule range must not exceed 31 days")
    source_norm = source.strip().lower() if source else None

    if source_norm and source_norm not in (*SYNC_SCHEDULE_SOURCES, "catalog"):
        raise AppError(400, "bad_arguments", "Unknown schedule source")
    cache_key = f"schedule:v5:{source_norm or 'all'}:{int(start.timestamp())}:{int(end.timestamp())}:{release_type}"
    cached_resp = get_cached(request, cache, await cache.get_json(cache_key, scope=request.scope))
    if cached_resp is not None:
        return cached_resp

    async def load():
        snapshot = await get_freshness(session, "schedule", "all", source=None if source_norm == "catalog" else source_norm)
        rows = await get_schedule(session, start=start, end=end, source=source_norm, release_type=release_type)
        state = assess_freshness(snapshot, has_data=bool(rows) or snapshot is not None)

        refresh_source = pick_source("sync_schedule", source_norm, SYNC_SCHEDULE_SOURCES, "shikimori")
        refresh_payload = {"scope": "schedule"}

        if state in ("expired", "absent"):
            job_id = await enqueue_refresh(
                session, kind="sync_schedule", source=refresh_source, payload=refresh_payload
            )
            return await pending_response(
                request,
                session,
                kind="sync_schedule",
                source=refresh_source,
                payload=refresh_payload,
                snapshot=snapshot,
                job_id=job_id,
            )

        job_id: int | None = None
        refresh_queued = False
        if state == "stale":
            job_id = await try_enqueue_refresh(
                session, kind="sync_schedule", source=refresh_source, payload=refresh_payload
            )
            refresh_queued = job_id is not None

        meta = make_meta(state, snapshot, job_id=job_id, refresh_queued=refresh_queued)
        payload = {
            "items": [schedule_out(event) for event in rows],
            "meta": meta.model_dump(),
        }
        ttl = cache_ttl_for(state, snapshot, settings)
        return await cached_response(request, cache, cache_key, payload, meta, ttl)

    return await share_miss(request, cache, cache_key, load)


@router.get("/updates", response_model=UpdatesResponse, summary="Последние обновления озвучек")
async def updates(
    request: Request,
    source: str | None = Query(None, max_length=32),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    source_norm = source.strip().lower() if source else None
    cache_key = f"updates:{source_norm or 'all'}:{limit}"
    cached_resp = get_cached(request, cache, await cache.get_json(cache_key))
    if cached_resp is not None:
        return cached_resp
    snapshot = await get_freshness(session, "updates", "all", source=source_norm if source_norm else None)
    rows = await get_updates(session, source=source_norm, limit=limit)
    state = assess_freshness(snapshot, has_data=bool(rows) or snapshot is not None)

    refresh_source = pick_source("sync_updates", source_norm, ("shikimori", "aniliberty", "animego"), "shikimori")
    refresh_payload = {"scope": "updates"}

    if state in ("expired", "absent"):
        job_id = await enqueue_refresh(session, kind="sync_updates", source=refresh_source, payload=refresh_payload)
        return await pending_response(
            request,
            session,
            kind="sync_updates",
            source=refresh_source,
            payload=refresh_payload,
            snapshot=snapshot,
            job_id=job_id,
        )

    job_id: int | None = None
    refresh_queued = False
    if state == "stale":
        job_id = await try_enqueue_refresh(session, kind="sync_updates", source=refresh_source, payload=refresh_payload)
        refresh_queued = job_id is not None

    meta = make_meta(state, snapshot, job_id=job_id, refresh_queued=refresh_queued)
    payload = {
        "items": [update_out(entry, anime) for entry, anime in rows],
        "meta": meta.model_dump(),
    }
    ttl = cache_ttl_for(state, snapshot, settings)
    return await cached_response(request, cache, cache_key, payload, meta, ttl)


@router.get("/season/current", response_model=SeasonResponse, summary="Текущий сезон аниме")
async def season_current(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    year, season_name = current_season()
    entity_key = f"{year}:{season_name}"
    cache_key = f"season:v3:{entity_key}"
    cached_resp = get_cached(request, cache, await cache.get_json(cache_key))
    if cached_resp is not None:
        return cached_resp
    snapshot = await get_freshness(session, "season", entity_key)
    items = await season_anime(session, year=year, season=season_name)
    state = assess_freshness(snapshot, has_data=bool(items) or snapshot is not None)

    refresh_source = pick_source("sync_season", None, ("shikimori", "aniliberty"), "shikimori")
    refresh_payload = {"year": year, "season": season_name}

    if state in ("expired", "absent"):
        job_id = await enqueue_refresh(session, kind="sync_season", source=refresh_source, payload=refresh_payload)
        return await pending_response(
            request,
            session,
            kind="sync_season",
            source=refresh_source,
            payload=refresh_payload,
            snapshot=snapshot,
            job_id=job_id,
        )

    job_id: int | None = None
    refresh_queued = False
    if state == "stale":
        job_id = await try_enqueue_refresh(session, kind="sync_season", source=refresh_source, payload=refresh_payload)
        refresh_queued = job_id is not None

    meta = make_meta(state, snapshot, job_id=job_id, refresh_queued=refresh_queued)
    cards = await list_items(session, items)
    pending = await unscheduled_premieres(session, items, utcnow())
    payload = {
        "unscheduled": [card for card in cards if card["id"] in pending],
        "year": year,
        "season": season_name,
        "items": cards,
        "meta": meta.model_dump(),
    }
    ttl = cache_ttl_for(state, snapshot, settings)
    return await cached_response(request, cache, cache_key, payload, meta, ttl)
