from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_cache, verify_api_key
from app.api.responses import api_response, payload_with_meta, route_label
from app.api.schemas.common import ResolveStreamRequest, ResolveStreamResponse, StreamsResponse
from app.api.services.freshness import (
    enqueue_refresh,
    local_meta,
    pending_response,
    try_enqueue_refresh,
)
from app.core.db import get_session
from app.core.errors import AppError
from app.core.metrics import PENDING_RESPONSES_TOTAL
from app.core.redis import Cache
from app.domain.freshness import utcnow
from app.domain.models import Anime, Job
from app.domain.repositories import get_episode, get_streams
from app.domain.serializers import stream_out
from app.workers.queue import job_key_for

router = APIRouter(tags=["Streams"], dependencies=[Depends(verify_api_key)])

DIRECT_KINDS = ("hls", "mp4", "dash")


def _resolve_payload(
    *,
    anime_id: int,
    season: int,
    number: int,
    episode_id: int | None = None,
    translation_id: int | None = None,
    source: str | None = None,
    quality: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"anime_id": anime_id, "season": season, "number": number}
    if episode_id is not None:
        payload["episode_id"] = episode_id
    if translation_id is not None:
        payload["translation_id"] = translation_id
    if source:
        payload["source"] = source
    if quality is not None:
        payload["quality"] = quality
    return payload


@router.get(
    "/anime/{anime_id}/episodes/{number}/streams",
    response_model=StreamsResponse,
    summary="Потоки эпизода: embed и прямые ссылки с TTL",
)
async def episode_streams(
    request: Request,
    anime_id: int = Path(..., gt=0),
    number: int = Path(..., ge=0),
    season: int = Query(1, ge=0),
    translation_id: int | None = Query(None, gt=0),
    source: str | None = Query(None, max_length=32),
    quality: int | None = Query(None, ge=0, le=4320),
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
) -> Any:
    _ = cache  # streams не кэшируются в Redis: у прямых ссылок свой TTL
    anime = await session.get(Anime, anime_id)
    if anime is None:
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source="shikimori",
            payload={"anime_id": anime_id},
        )

    source_norm = source.strip().lower() if source else None
    episode = await get_episode(session, anime_id, season, number)
    base_payload = _resolve_payload(
        anime_id=anime_id,
        season=season,
        number=number,
        episode_id=episode.id if episode is not None else None,
        translation_id=translation_id,
        source=source_norm,
        quality=quality,
    )
    if episode is None:
        return await pending_response(
            request,
            session,
            kind="resolve_stream",
            source="links",
            payload=base_payload,
        )

    rows = await get_streams(
        session,
        anime_id=anime_id,
        episode_id=episode.id,
        translation_id=translation_id,
        source=source_norm,
        quality=quality,
    )
    if not rows:
        return await pending_response(
            request,
            session,
            kind="resolve_stream",
            source="links",
            payload=base_payload,
        )

    items = [stream_out(video, translation) for video, translation in rows]
    sources = sorted({video.source for video, _ in rows})
    has_direct = any(video.kind in DIRECT_KINDS for video, _ in rows)

    job_id: int | None = None
    refresh_queued = False
    if not has_direct and not await session.scalar(
        select(Job.id)
        .where(
            Job.job_key == job_key_for("resolve_stream", "links", base_payload),
            Job.state == "done",
            Job.updated_at > utcnow() - timedelta(minutes=5),
        )
        .limit(1)
    ):
        # embed-ссылки уже можно показывать; прямые потоки резолвим в фоне.
        job_id = await try_enqueue_refresh(session, kind="resolve_stream", source="links", payload=base_payload)
        refresh_queued = job_id is not None

    meta = local_meta(sources=sources, job_id=job_id, refresh_queued=refresh_queued)
    payload = payload_with_meta({"items": items}, meta)
    return api_response(request, payload, meta=meta, headers={"Cache-Control": "no-store"})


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
    anime = await session.get(Anime, body.anime_id)
    if anime is None:
        raise AppError(404, "not_found", f"Anime {body.anime_id} is not mirrored yet")

    source_norm = body.source.strip().lower() if body.source else None
    if body.source is not None and not source_norm:
        raise AppError(400, "bad_arguments", "Field 'source' must not be blank")
    payload_job = _resolve_payload(
        anime_id=body.anime_id,
        season=body.season,
        number=body.episode_number,
        translation_id=body.translation_id,
        source=source_norm,
        quality=body.quality,
    )
    job_id = await enqueue_refresh(session, kind="resolve_stream", source="links", payload=payload_job)
    meta = local_meta(job_id=job_id, refresh_queued=True)
    content = {"status": "pending", "job_id": job_id, "meta": meta.model_dump()}
    PENDING_RESPONSES_TOTAL.labels(route=route_label(request)).inc()
    headers = {
        "Location": f"/api/v2/jobs/{job_id}",
        "Retry-After": "2",
        "Cache-Control": "no-store",
    }
    return api_response(request, content, meta=meta, status_code=202, headers=headers)
