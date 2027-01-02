from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.api.schemas.common import (
    ResolveStreamRequest,
)
from app.application import Call, Result, api_response, payload_with_meta, route_label
from app.application.freshness import (
    enqueue_refresh,
    local_meta,
    pending_response,
    try_enqueue_refresh,
)
from app.core.errors import AppError
from app.core.metrics import PENDING_RESPONSES_TOTAL
from app.domain.freshness import utcnow
from app.domain.models import AnimeExternalId, AnimeSection, Episode, Job
from app.domain.playback import playback_ids, playback_seasons
from app.domain.repositories import get_anime, get_streams
from app.domain.serializers import stream_out
from app.workers.queue import job_key_for

StreamFormat = Literal["hls", "dash", "mp4", "embed", "auto"]
DIRECT_KINDS = ("hls", "dash", "mp4")


def _select_format(items, stream_format: StreamFormat | None):
    if stream_format is None:
        return items
    if stream_format != "auto":
        return [item for item in items if item["kind"] == stream_format]

    def selection(item):
        return item["provider"], item["source"], (item["translation"] or {}).get("id")

    priority = (*DIRECT_KINDS, "embed")
    best = {}
    for item in items:
        key = selection(item)
        best[key] = min(best.get(key, "embed"), item["kind"], key=priority.index)
    return [item for item in items if item["kind"] == best[selection(item)]]


def _player_items(rows, provider: str | None = None):
    items = [stream_out(video, translation) for video, translation in rows]
    if provider is not None:
        selected = provider.strip().casefold()
        items = [item for item in items if item["provider"].strip().casefold() == selected]

    # AnimeGO embeds the same Kodik episode with its own query parameters.
    # Filter only cross-source copies after applying the requested filters.
    def identity(item):
        tr = item["translation"] or {}
        return (item["url"].partition("?")[0], tr.get("name"), tr.get("type"))

    native = {identity(item) for item in items if item["source"] == "kodik" and item["kind"] == "embed"}
    return [
        item
        for item in items
        if not (
            item["source"] == "animego"
            and item["provider"] == "kodik"
            and item["kind"] == "embed"
            and identity(item) in native
        )
    ]


def _group_players(items):
    players = {}
    for item in items:
        translations = players.setdefault(item["provider"], {})
        tr = item["translation"]
        if tr is not None:
            entry = translations.setdefault(
                tr["id"],
                {**{k: tr[k] for k in ("id", "name", "type", "source")}, "modes": [], "qualities": []},
            )
            entry["modes"] = sorted(set(entry["modes"]) | {item["kind"]})
            if item["quality"]:
                entry["qualities"] = sorted(set(entry["qualities"]) | {item["quality"]}, reverse=True)
            entry["embed_only"] = entry["modes"] == ["embed"]
    return [
        {
            "provider": provider,
            "translations": sorted(translations.values(), key=lambda tr: ((tr["name"] or "").casefold(), tr["id"])),
        }
        for provider, translations in sorted(players.items())
    ]


def _resolve_payload(
    *,
    anime_id: int,
    season: int,
    number: int,
    provider: str | None = None,
    episode_id: int | None = None,
    translation_id: int | None = None,
    source: str | None = None,
    quality: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"anime_id": anime_id, "season": season, "number": number}
    if provider:
        payload["provider"] = provider.strip().casefold()
    if episode_id is not None:
        payload["episode_id"] = episode_id
    if translation_id is not None:
        payload["translation_id"] = translation_id
    if source:
        payload["source"] = source
    if quality is not None:
        payload["quality"] = quality
    return payload


async def episode_subtitles(
    *,
    request: Call,
    anime_id: int = Field(..., gt=0),
    number: int = Field(..., ge=1, le=100000),
    session: AsyncSession,
) -> Result:
    anime = await get_anime(session, anime_id)
    if anime is None:
        return await pending_response(
            request, session, kind="sync_anime", source="shikimori", payload={"anime_id": anime_id}
        )

    ids = await playback_ids(session, anime)
    refs = await session.scalars(
        select(AnimeExternalId.external_id).where(
            AnimeExternalId.anime_id.in_(ids), AnimeExternalId.source == "mal"
        )
    )
    mal_ids = {int(ref) for ref in refs if ref.isdecimal() and int(ref) > 0}
    if len(mal_ids) != 1:
        return api_response(request, {"items": []})

    mal_id = mal_ids.pop()
    payload = {"anime_id": anime.id, "mal_id": mal_id, "number": number}
    row = await session.get(AnimeSection, (anime.id, f"anime365:{number}"))
    if not row or row.data.get("mal_id") != mal_id or row.data.get("vtt_checked") is not True:
        return await pending_response(request, session, kind="sync_subtitles", source="links", payload=payload)

    items = row.data["items"]
    ttl = timedelta(days=1) if items and not row.data.get("partial") else timedelta(minutes=30)
    if utcnow() - row.fetched_at >= ttl:
        await try_enqueue_refresh(session, kind="sync_subtitles", source="links", payload=payload)
    return api_response(request, {"items": items})


async def episode_players(
    *,
    request: Call,
    anime_id: int = Field(..., gt=0),
    number: int = Field(..., ge=0),
    season: int = Field(1, ge=0),
    session: AsyncSession,
) -> Result:
    return await _episode_response(request, session, anime_id, number, season, group_players=True)


async def episode_streams(
    *,
    request: Call,
    anime_id: int = Field(..., gt=0),
    number: int = Field(..., ge=0),
    season: int = Field(1, ge=0),
    translation_id: int | None = Field(None, gt=0, description="Internal translation.id from players"),
    source: str | None = Field(None, max_length=32),
    provider: str | None = Field(
        None, max_length=40, pattern="\\S", description="Плеер из items[].provider в /players"
    ),
    quality: int | None = Field(None, ge=0, le=4320),
    stream_format: StreamFormat | None = Field(
        None, alias="format", description="auto выбирает HLS → DASH → MP4 → embed для каждого плеера и перевода"
    ),
    session: AsyncSession,
) -> Result:
    return await _episode_response(
        request,
        session,
        anime_id,
        number,
        season,
        translation_id=translation_id,
        source=source,
        provider=provider,
        stream_format=stream_format,
        quality=quality,
    )


async def _episode_response(
    request: Call,
    session: AsyncSession,
    anime_id: int,
    number: int,
    season: int,
    *,
    group_players: bool = False,
    stream_format: StreamFormat | None = None,
    provider: str | None = None,
    translation_id: int | None = None,
    source: str | None = None,
    quality: int | None = None,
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

    source_norm = source.strip().lower() if source else None
    ids = await playback_ids(session, anime)
    seasons = await playback_seasons(session, ids, season)
    episodes = list(
        await session.scalars(
            select(Episode).where(Episode.anime_id.in_(ids), Episode.number == number, Episode.season.in_(seasons))
        )
    )
    episode = next((e for e in episodes if e.anime_id == anime_id and e.season == season), None)
    base_payload = _resolve_payload(
        anime_id=anime_id,
        season=season,
        number=number,
        provider=provider,
        episode_id=episode.id if episode is not None else None,
        translation_id=translation_id,
        source=source_norm,
        quality=quality,
    )
    if not episodes:
        return await pending_response(
            request,
            session,
            kind="resolve_stream",
            source="links",
            payload=base_payload,
        )

    rows = await get_streams(
        session,
        anime_ids=ids,
        episode_ids=[e.id for e in episodes],
        translation_id=translation_id,
        source=source_norm,
        quality=quality,
    )
    items = _select_format(_player_items(rows, provider), stream_format)
    recent_lookup = (
        select(Job.id)
        .where(
            Job.job_key == job_key_for("resolve_stream", "links", base_payload),
            Job.state == "done",
            Job.updated_at > utcnow() - timedelta(minutes=5),
        )
        .limit(1)
    )
    if not items:
        if stream_format not in (None, "auto") and await session.scalar(recent_lookup):
            raise AppError(404, "format_unavailable", "Requested stream format unavailable")
        return await pending_response(
            request,
            session,
            kind="resolve_stream",
            source="links",
            payload=base_payload,
        )

    sources = sorted({item["source"] for item in items})
    has_direct = any(item["kind"] in DIRECT_KINDS for item in items)

    job_id: int | None = None
    refresh_queued = False
    unfiltered = not source_norm and provider is None and translation_id is None
    if (not has_direct or unfiltered) and not await session.scalar(recent_lookup):
        job_id = await try_enqueue_refresh(session, kind="resolve_stream", source="links", payload=base_payload)
        refresh_queued = job_id is not None

    meta = local_meta(sources=sources, job_id=job_id, refresh_queued=refresh_queued)
    data = {"items": _group_players(items)} if group_players else {"items": items, "embed_only": not has_direct}
    payload = payload_with_meta(data, meta)
    response = api_response(request, payload, meta=meta, headers={"Cache-Control": "no-store"})
    if has_direct and hasattr(request.resources, "poster_client"):
        target = episode or episodes[0]
        response.background = BackgroundTask(request.resources.poster_client.preview, target.id, True)
    return response


async def resolve_streams(*, request: Call, body: ResolveStreamRequest, session: AsyncSession) -> Result:
    anime = await get_anime(session, body.anime_id)
    if anime is None:
        raise AppError(404, "not_found", f"Anime {body.anime_id} is not mirrored yet")

    source_norm = body.source.strip().lower() if body.source else None
    if body.source is not None and not source_norm:
        raise AppError(400, "bad_arguments", "Field 'source' must not be blank")
    payload_job = _resolve_payload(
        anime_id=anime.id,
        season=body.season,
        number=body.episode_number,
        translation_id=body.translation_id,
        source=source_norm,
        provider=body.provider,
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
