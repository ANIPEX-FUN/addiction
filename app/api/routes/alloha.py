"""Stateless Alloha selection. The client supplies the current state with each event."""

from datetime import datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import api_response, payload_with_meta
from app.api.schemas.common import Meta
from app.api.services.freshness import local_meta, pending_response
from app.core.db import get_session
from app.core.errors import AppError
from app.domain.freshness import utcnow
from app.domain.models import Episode, Job, Translation, VideoSource
from app.domain.playback import playback_ids, playback_seasons
from app.domain.repositories import get_anime
from app.domain.serializers import playback_headers
from app.domain.translations import display_name
from app.workers.queue import job_key_for

router = APIRouter(prefix="/anime/{anime_id}/players/alloha", tags=["Alloha"], dependencies=[Depends(verify_api_key)])
Number = Annotated[int, Field(gt=0, le=2147483647)]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    season: Number = 1
    episode: Number = 1
    translation: Number | None = None


class SeasonEvent(BaseModel, extra="forbid"):
    event: Literal["sp_season"]
    season: Number


class EpisodeEvent(BaseModel, extra="forbid"):
    event: Literal["sp_episode"]
    episode: Number


class TranslationEvent(BaseModel, extra="forbid"):
    event: Literal["sp_translation"]
    translation: Number


class Option(BaseModel):
    translation: int | None
    name: str | None
    source: str
    headers: dict[str, str]
    stream_id: int
    url: str
    expires_at: datetime | None


class Player(BaseModel):
    selection: Selection
    available_episodes: dict[str, list[int]]
    items: list[Option]
    meta: Meta


def translation_code(video, tr):
    # IDs in postMessage refer to the player, not our translation primary key.
    code = parse_qs(urlsplit(video.url).query).get("translation", [""])[0]
    if not code and video.source == "alloha" and tr:
        code = tr.translation_id
    code = code.removeprefix("t")
    if code.isascii() and code.isdigit() and len(code) <= 10 and 0 < int(code) <= 2147483647:
        return int(code)
    return None


async def resolve(request, session, anime_id, state):
    anime = await get_anime(session, anime_id)
    if anime:
        anime_id = anime.id
    if not anime:
        raise AppError(404, "not_found", "Unknown anime")
    ids = await playback_ids(session, anime)
    seasons = await playback_seasons(session, ids, state.season)
    now = utcnow()
    valid = (
        VideoSource.anime_id.in_(ids),
        VideoSource.kind == "embed",
        VideoSource.state == "ready",
        (VideoSource.expires_at.is_(None)) | (VideoSource.expires_at > now),
        (VideoSource.source == "alloha") | VideoSource.stream_key.endswith(":alloha"),
    )
    rows = await session.execute(
        select(VideoSource, Translation)
        .join(Episode, Episode.id == VideoSource.episode_id)
        .outerjoin(Translation, Translation.id == VideoSource.translation_id)
        .where(*valid, Episode.season.in_(seasons), Episode.number == state.episode)
        .order_by((VideoSource.source == "alloha").desc(), VideoSource.id)
    )
    options = {}
    for video, tr in rows:
        code = translation_code(video, tr)
        if state.translation is not None and code != state.translation:
            continue
        options.setdefault(
            (code, video.url),
            dict(
                translation=code,
                name=display_name(tr.name) if tr else None,
                source=video.source,
                stream_id=video.id,
                headers=playback_headers(video),
                url=video.url,
                expires_at=video.expires_at,
            ),
        )
    if not options:
        payload = dict(anime_id=anime_id, season=state.season, number=state.episode, source="alloha")
        previous = await session.scalar(
            select(Job.state)
            .where(
                Job.job_key == job_key_for("resolve_stream", "links", payload),
                Job.updated_at > now - timedelta(minutes=5),
            )
            .order_by(Job.id.desc())
            .limit(1)
        )
        if previous == "done":
            raise AppError(404, "not_found", "Alloha selection unavailable")
        if previous in ("dead", "failed"):
            raise AppError(503, "upstream_unavailable", "Alloha lookup failed")
        return await pending_response(request, session, kind="resolve_stream", source="links", payload=payload)
    # This is a local snapshot. A request for an uncached episode triggers resolution.
    available = {}
    for season, number in await session.execute(
        select(Episode.season, Episode.number)
        .join(VideoSource, VideoSource.episode_id == Episode.id)
        .where(*valid)
        .distinct()
        .order_by(Episode.season, Episode.number)
    ):
        available.setdefault(str(season), []).append(number)
    meta = local_meta(sources=sorted({v["source"] for v in options.values()}))
    return api_response(
        request,
        payload_with_meta(
            {"selection": state.model_dump(), "available_episodes": available, "items": list(options.values())}, meta
        ),
        meta=meta,
        headers={"Cache-Control": "no-store"},
    )


responses = {
    202: {"description": "Lookup queued. Retry the same selection after the job completes."},
    404: {"description": "Unknown anime or unavailable selection"},
    503: {"description": "Provider unavailable"},
}


@router.get("", response_model=Player, responses=responses)
async def alloha_player(
    request: Request,
    anime_id: Annotated[int, Path(gt=0)],
    state: Annotated[Selection, Query()],
    session: AsyncSession = Depends(get_session),
):
    return await resolve(request, session, anime_id, state)


@router.post("/events", response_model=Player, responses=responses)
async def alloha_event(
    request: Request,
    anime_id: Annotated[int, Path(gt=0)],
    state: Annotated[Selection, Query()],
    change: Annotated[SeasonEvent | EpisodeEvent | TranslationEvent, Body(discriminator="event")],
    session: AsyncSession = Depends(get_session),
):
    if isinstance(change, SeasonEvent):
        state = Selection(season=change.season)
    elif isinstance(change, EpisodeEvent):
        state.episode = change.episode
    else:
        state.translation = change.translation
    return await resolve(request, session, anime_id, state)
