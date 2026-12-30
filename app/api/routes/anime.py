from __future__ import annotations

import hashlib
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_cache, verify_api_key
from app.api.responses import api_response, payload_with_meta
from app.api.schemas.common import AnimeEnvelope, EpisodeListResponse, TranslationListResponse
from app.api.services.freshness import (
    cache_ttl_for,
    cached_response,
    enqueue_refresh,
    get_cached,
    local_meta,
    make_meta,
    pending_response,
    share_miss,
    try_enqueue_refresh,
)
from app.core.config import Settings
from app.core.db import get_session
from app.core.errors import AppError
from app.core.redis import Cache
from app.domain.adaptive import ARCHIVE, DAILY, interval
from app.domain.freshness import assess_freshness, get_freshness, utcnow
from app.domain.models import Anime
from app.domain.playback import playback_ids, playback_seasons
from app.domain.profiles import enrich_detail, load_sections, profiles
from app.domain.refresh import supports, sync_anime_request
from app.domain.repositories import (
    get_anime,
    get_anime_by_external,
    get_episodes,
    get_external_ids,
    get_titles,
    get_translations,
)
from app.domain.serializers import anime_detail, episode_items, translation_out

router = APIRouter(prefix="/anime", tags=["Anime"], dependencies=[Depends(verify_api_key)])


async def _detail_snapshot(session, cache, anime, kind, *, demand=None):
    today = utcnow().date()
    cadence = interval(anime, today)
    archive = cadence == ARCHIVE
    if archive:
        popular = await cache.popular_archive(anime.id, today.toordinal())
        if demand is not None:
            demand["popular"] = popular
        if popular:
            cadence = DAILY
    return await get_freshness(session, kind, str(anime.id), cadence=cadence, archive=archive)


async def _refresh_stale(session, anime_id, external_ids, snapshot, preferred=None):
    # A successful sync updates all three detail keys for just one source.
    # Refresh every overdue source; report the first committed job to the client.
    sources = list(snapshot.due_sources) if snapshot else []
    if preferred in sources:
        sources.remove(preferred)
        sources.insert(0, preferred)
    first = None
    requests = [sync_anime_request(anime_id, external_ids, preferred_source=name) for name in sources or [preferred]]
    for source, payload in requests:
        job = await try_enqueue_refresh(session, kind="sync_anime", source=source, payload=payload)
        first = first or job
    return first


async def _serve_anime(
    request: Request,
    session: AsyncSession,
    cache: Cache,
    settings: Settings,
    anime: Anime,
    *,
    preferred_source: str | None = None,
    alias_key: str | None = None,
) -> Any:
    demand = {"id": anime.id}
    snapshot = await _detail_snapshot(session, cache, anime, "anime", demand=demand)
    state = assess_freshness(snapshot, has_data=True)
    cache_key = f"anime:rich:v2:{anime.id}"

    external_ids = await get_external_ids(session, anime.id)
    source, refresh_payload = sync_anime_request(
        anime.id,
        external_ids,
        preferred_source=snapshot.due_sources[0] if snapshot and snapshot.due_sources else preferred_source,
    )

    # Calendar-only titles have no detail worker. Their internal ID is not a Shikimori ID.
    can_refresh = any(supports("sync_anime", item.source) for item in external_ids)
    if state == "expired" and can_refresh:
        job_id = await enqueue_refresh(session, kind="sync_anime", source=source, payload=refresh_payload)
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source=source,
            payload=refresh_payload,
            snapshot=snapshot,
            job_id=job_id,
        )

    anime_id = anime.id
    titles = await get_titles(session, anime_id)
    item = anime_detail(anime, external_ids, titles)
    sections = await load_sections(session, [anime_id])
    enrich_detail(item, sections[anime_id])

    job_id: int | None = None
    refresh_queued = False
    if state == "stale" and can_refresh:
        job_id = await _refresh_stale(session, anime.id, external_ids, snapshot, preferred_source)
        refresh_queued = job_id is not None

    meta = make_meta(state, snapshot, job_id=job_id, refresh_queued=refresh_queued)
    payload = payload_with_meta({"item": item}, meta)
    ttl = cache_ttl_for(state, snapshot, settings)
    await session.commit()
    if alias_key:
        await cache.set_json(alias_key, demand, min(ttl, 60))
    return await cached_response(request, cache, cache_key, payload, meta, min(ttl, 120))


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
    source_norm = source.strip().lower()
    ext_id = external_id.strip()
    if not source_norm or not ext_id:
        raise AppError(400, "bad_arguments", "Source and external_id must not be blank")

    digest = hashlib.sha256(ext_id.encode()).hexdigest()
    alias = f"anime:external:v1:{source_norm}:{digest}"
    demand = await cache.get_json(alias)
    anime_id = demand.get("id") if isinstance(demand, dict) else None
    if isinstance(anime_id, int) and (
        "popular" not in demand or demand["popular"] == await cache.popular_archive(anime_id, utcnow().date().toordinal())
    ):
        cached = await cache.get_json(f"anime:rich:v2:{anime_id}", scope=request.scope)
        response = get_cached(request, cache, cached)
        if response is not None:
            if settings.poster_base_url:
                background.add_task(request.app.state.poster_client.title_previews, anime_id)
            return response

    async def load():
        anime = await get_anime_by_external(session, source_norm, ext_id)
        if anime is None:
            if supports("sync_anime", source_norm):
                return await pending_response(
                    request,
                    session,
                    kind="sync_anime",
                    source=source_norm,
                    payload={"source": source_norm, "external_id": ext_id},
                )
            raise AppError(404, "not_found", f"Anime {source_norm}:{ext_id} is not mirrored")
        if settings.poster_base_url:
            background.add_task(request.app.state.poster_client.title_previews, anime.id)
        return await _serve_anime(request, session, cache, settings, anime, preferred_source=source_norm, alias_key=alias)

    return await share_miss(request, cache, alias, load)


@router.get("/{anime_ref}/metadata", summary="Метаданные по источникам")
async def title_metadata(request: Request, anime_ref: str, session: AsyncSession = Depends(get_session, scope="function")):
    anime = await get_anime(session, anime_ref)
    if not anime:
        raise AppError(404, "not_found", "Anime not found")
    groups = await load_sections(session, [anime.id])
    sources = {
        source: {"fetched_at": record.fetched_at, "data": record.data}
        for source, record in profiles(groups[anime.id]).items()
    }
    meta = local_meta(sources=list(sources))
    return api_response(request, payload_with_meta({"anime_id": anime.id, "sources": sources}, meta), meta=meta)


@router.get("/{anime_ref}", response_model=AnimeEnvelope, summary="Карточка аниме")
async def anime_detail_view(
    request: Request,
    background: BackgroundTasks,
    anime_ref: str = Path(..., min_length=1, max_length=255),
    session: AsyncSession = Depends(get_session, scope="function"),
    cache: Cache = Depends(get_cache),
    settings: Settings = Depends(get_app_settings),
) -> Any:
    ref = anime_ref.strip()
    if not ref:
        raise AppError(400, "bad_arguments", "anime_ref must not be blank")
    if ref.isdecimal():
        cached_resp = get_cached(request, cache, await cache.get_json(f"anime:rich:v2:{int(ref)}", scope=request.scope))
        if cached_resp is not None:
            if settings.poster_base_url:
                background.add_task(request.app.state.poster_client.title_previews, int(ref))
            return cached_resp

    async def load():
        anime = await get_anime(session, ref)
        if anime is None:
            return await pending_response(
                request,
                session,
                kind="sync_anime",
                source="shikimori",
                payload={"anime_ref": ref},
            )
        if settings.poster_base_url:
            background.add_task(request.app.state.poster_client.title_previews, anime.id)
        return await _serve_anime(request, session, cache, settings, anime)

    return await share_miss(request, cache, f"anime:{ref}", load)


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
    anime = await get_anime(session, anime_id)
    if anime:
        anime_id = anime.id
    if anime is None:
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source="shikimori",
            payload={"anime_id": anime_id},
        )

    if settings.poster_base_url:
        background.add_task(request.app.state.poster_client.title_previews, anime.id)
    snapshot = await _detail_snapshot(session, cache, anime, "episodes")
    ids = await playback_ids(session, anime)
    state = assess_freshness(snapshot, has_data=snapshot is not None)
    cache_key = f"episodes:v3:{ids}:{season if season is not None else 'all'}"

    if state in ("fresh", "stale"):
        cached = await cache.get_json(cache_key)
        cached_resp = get_cached(request, cache, cached)
        if cached_resp is not None and cached_resp.headers.get("X-Data-Freshness") == state:
            return cached_resp

    episodes = await get_episodes(session, ids, season=season)
    state = assess_freshness(snapshot, has_data=bool(episodes) or snapshot is not None)
    external_ids = await get_external_ids(session, anime_id)
    source, refresh_payload = sync_anime_request(
        anime_id, external_ids, preferred_source=snapshot.due_sources[0] if snapshot and snapshot.due_sources else None
    )

    if state in ("expired", "absent"):
        job_id = await enqueue_refresh(session, kind="sync_anime", source=source, payload=refresh_payload)
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source=source,
            payload=refresh_payload,
            snapshot=snapshot,
            job_id=job_id,
        )

    job_id: int | None = None
    refresh_queued = False
    if state == "stale":
        job_id = await _refresh_stale(session, anime.id, external_ids, snapshot)
        refresh_queued = job_id is not None

    meta = make_meta(state, snapshot, job_id=job_id, refresh_queued=refresh_queued)
    seasons = await playback_seasons(session, ids, 1)
    items = await episode_items(session, anime, episodes, ids, seasons)
    if settings.poster_base_url:
        base = settings.poster_base_url.rstrip("/")
        for item in items:
            item["preview_url"] = f"{base}/api/v2/previews/{item['id']}.webp"
    payload = payload_with_meta({"items": items}, meta)
    ttl = cache_ttl_for(state, snapshot, settings)
    return await cached_response(request, cache, cache_key, payload, meta, ttl)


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
    anime = await get_anime(session, anime_id)
    if anime:
        anime_id = anime.id
    if anime is None:
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source="shikimori",
            payload={"anime_id": anime_id},
        )

    snapshot = await _detail_snapshot(session, cache, anime, "translations")
    ids = await playback_ids(session, anime)
    state = assess_freshness(snapshot, has_data=snapshot is not None)
    cache_key = f"translations:v2:{ids}"

    if state in ("fresh", "stale"):
        cached = await cache.get_json(cache_key)
        cached_resp = get_cached(request, cache, cached)
        if cached_resp is not None and cached_resp.headers.get("X-Data-Freshness") == state:
            return cached_resp

    translations = await get_translations(session, ids)
    state = assess_freshness(snapshot, has_data=bool(translations) or snapshot is not None)
    external_ids = await get_external_ids(session, anime_id)
    source, refresh_payload = sync_anime_request(
        anime_id, external_ids, preferred_source=snapshot.due_sources[0] if snapshot and snapshot.due_sources else None
    )

    if state in ("expired", "absent"):
        job_id = await enqueue_refresh(session, kind="sync_anime", source=source, payload=refresh_payload)
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source=source,
            payload=refresh_payload,
            snapshot=snapshot,
            job_id=job_id,
        )

    job_id: int | None = None
    refresh_queued = False
    if state == "stale":
        job_id = await _refresh_stale(session, anime.id, external_ids, snapshot)
        refresh_queued = job_id is not None

    meta = make_meta(state, snapshot, job_id=job_id, refresh_queued=refresh_queued)
    payload = payload_with_meta({"items": [translation_out(translation) for translation in translations]}, meta)
    ttl = cache_ttl_for(state, snapshot, settings)
    return await cached_response(request, cache, cache_key, payload, meta, ttl)
