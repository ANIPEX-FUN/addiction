from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from app.domain.genres import normalize
from app.domain.models import (
    Anime,
    AnimeExternalId,
    AnimeTitle,
    Episode,
    SourceState,
    Translation,
    UpdateEntry,
    VideoSource,
)
from app.domain.posters import public_poster
from app.domain.ratings import source_scores, source_votes
from app.domain.schedule import Event
from app.domain.translations import display_name


def _score(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def external_out(ext):
    return dict(source=ext.source, external_id=ext.external_id, id_type=ext.id_type, url=ext.url)


def anime_list_item(anime: Anime) -> dict[str, Any]:
    info = anime.info or {}
    scores = {k: float(v) for k, v in source_scores(info).items()}
    aired = max(
        (
            int(info[k])
            for k in ("episodes_aired", "liberty_aired", "kodik_aired")
            if isinstance(info.get(k), (float, int)) and float(info[k]).is_integer()
        ),
        default=None,
    )
    if anime.status == "anons":
        aired = 0
    elif anime.status in ("released", "finished") and anime.episodes_total:
        aired = anime.episodes_total
    return {
        "id": anime.id,
        "slug": anime.slug,
        "title_ru": anime.title_ru,
        "title_en": anime.title_en,
        "title_jp": anime.title_jp,
        "kind": anime.kind,
        "status": anime.status,
        "year": anime.year,
        "season": anime.season,
        "episodes_total": anime.episodes_total,
        "episodes_aired": aired,
        "country": info.get("country") or info.get("origin"),
        "scores_by_source": scores,
        "votes_by_source": source_votes(info),
        "released_on": anime.released_on.isoformat() if anime.released_on else None,
        "poster_original_url": public_poster(anime.id, info, anime.poster_url),
        "next_episode_at": info.get("next_episode_at") or None,
        **{k: info.get(k) for k in ("aired_on", "rating", "backdrop_url")},
        "score": _score(anime.score),
        "poster_url": public_poster(anime.id, info, anime.poster_url, thumbnail=True),
        "genres": normalize(anime.genres or []),
    }


def anime_detail(
    anime: Anime,
    external_ids: Iterable[AnimeExternalId],
    titles: Iterable[AnimeTitle],
) -> dict[str, Any]:
    item = anime_list_item(anime)
    item["poster_url"] = item["poster_original_url"]
    info = anime.info or {}
    item["screenshots"] = info.get("screenshots") or [
        {"original": url} for url in info.get("kodik_screenshots") or [] if isinstance(url, str)
    ]
    item["trailers"] = info.get("trailers", [])
    item["score_stats"] = info.get("score_stats", [])
    item["franchise"] = info.get("franchise")
    item.update(
        {
            "episode_duration": anime.episode_duration,
            "description": anime.description,
            "studios": list(anime.studios or []),
            "external_ids": [
                {
                    "source": ext.source,
                    "external_id": ext.external_id,
                    "id_type": ext.id_type,
                    "url": ext.url,
                }
                for ext in external_ids
            ],
            "titles": sorted({title.title for title in titles if title.title}),
        }
    )
    return item


def episode_out(episode: Episode) -> dict[str, Any]:
    return {
        "id": episode.id,
        "season": episode.season,
        "number": episode.number,
        "title": episode.title,
        "air_date": episode.air_date.isoformat() if isinstance(episode.air_date, date) else episode.air_date,
        "is_released": bool(episode.is_released),
        **(episode.info or {}),
        "is_synthetic": getattr(episode, "is_synthetic", None),
    }


def translation_out(translation: Translation) -> dict[str, Any]:
    return {
        "id": translation.id,
        "source": translation.source,
        "translation_id": translation.translation_id,
        "name": display_name(translation.name),
        "type": translation.type,
        "player": translation.player,
        "series_from": translation.series_from,
        "series_to": translation.series_to,
    }


def playback_headers(video):
    headers = {k: v for k, v in (video.headers or {}).items() if k.lower() in {"origin", "referer", "user-agent"}}
    if video.source == "animego" and video.stream_key.endswith(":alloha"):
        headers.setdefault("Referer", "https://animego.me/")
    return headers


def stream_out(video: VideoSource, translation: Translation | None) -> dict[str, Any]:
    provider = video.stream_key.split(":", 6)
    return {
        "provider": (provider[6] if len(provider) == 7 else "") or video.source,
        "id": video.id,
        "source": video.source,
        "kind": video.kind,
        "quality": video.quality,
        "url": video.url,
        "headers": playback_headers(video),
        "timecodes": video.timecodes,
        "translation": (
            {
                "id": translation.id,
                "source": translation.source,
                "translation_id": translation.translation_id,
                "name": display_name(translation.name),
                "type": translation.type,
                "player": translation.player,
            }
            if translation is not None
            else None
        ),
        "resolved_at": video.resolved_at,
        "expires_at": video.expires_at,
    }


def schedule_out(event: Event) -> dict[str, Any]:
    entry, anime = event.entry, event.anime
    return {
        "release_type": event.release_type,
        "time_precision": event.time_precision,
        "sources": event.sources,
        "warnings": event.warnings,
        "id": entry.id,
        "anime_id": entry.anime_id,
        "source": entry.source,
        "external_id": entry.external_id,
        "title": entry.title,
        "air_at": entry.air_at,
        "episode_number": entry.episode_number,
        "anime_title": (anime.title_ru or anime.title_en or anime.title_jp) if anime is not None else None,
        "anime_poster_url": public_poster(anime.id, anime.info or {}, anime.poster_url, thumbnail=True) if anime is not None else None,
        "anime_slug": anime.slug if anime is not None else None,
    }


def update_out(entry: UpdateEntry, anime: Anime | None) -> dict[str, Any]:
    return {
        "id": entry.id,
        "anime_id": entry.anime_id,
        "source": entry.source,
        "external_id": entry.external_id,
        "kind": entry.kind,
        "title": entry.title,
        "url": entry.url,
        "published_at": entry.published_at,
        "anime_title": (anime.title_ru or anime.title_en or anime.title_jp) if anime is not None else None,
        "anime_slug": anime.slug if anime is not None else None,
    }


def job_out(job: Any) -> dict[str, Any]:
    return {
        "id": job.id,
        "job_key": job.job_key,
        "source": job.source,
        "kind": job.kind,
        "payload": job.payload or {},
        "priority": job.priority,
        "state": job.state,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "not_before": job.not_before,
        "locked_by": job.locked_by,
        "locked_at": job.locked_at,
        "last_error": job.last_error,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


def source_out(state: SourceState, *, now: datetime, queue: Any | None = None) -> dict[str, Any]:
    circuit_open = state.circuit_open_until is not None and state.circuit_open_until > now
    return {
        "source": state.source,
        "enabled": bool(state.enabled),
        "rate_limit_rps": float(state.rate_limit_rps),
        "burst": state.burst,
        "concurrency": state.concurrency,
        "circuit_open": circuit_open,
        "circuit_open_until": state.circuit_open_until,
        "last_success_at": state.last_success_at,
        "last_error": state.last_error,
        "token_configured": bool(state.token or state.token_checked_at),
        "token_checked_at": state.token_checked_at,
        "queued": queue.queued if queue is not None else 0,
        "running": queue.running if queue is not None else 0,
        "queue_age_seconds": queue.age_seconds if queue is not None else None,
    }


def short_description(description: str | None) -> str | None:
    text = " ".join((description or "").split())
    if len(text) <= 200:
        return text or None
    prefix = text[:200].rpartition(" ")[0] or text[:199]
    return prefix + "…"


async def list_items(session, items, *, include_short_description=False):
    from collections import defaultdict

    from sqlalchemy import select

    if not items:
        return []
    ids = defaultdict(list)
    query = (
        select(AnimeExternalId).where(AnimeExternalId.anime_id.in_([a.id for a in items])).order_by(AnimeExternalId.id)
    )
    for ext in await session.scalars(query):
        ids[ext.anime_id].append(external_out(ext))
    result = []
    for anime in items:
        item = dict(anime_list_item(anime), external_ids=ids[anime.id])
        if include_short_description:
            item["short_description"] = short_description(anime.description)
        result.append(item)
    return result


async def episode_items(session, anime, episodes, ids, seasons):
    from sqlalchemy import select

    stmt = (
        select(Episode.season, Episode.number, VideoSource.quality, VideoSource.timecodes, Translation)
        .join(Episode, Episode.id == VideoSource.episode_id)
        .outerjoin(Translation, Translation.id == VideoSource.translation_id)
        .where(VideoSource.anime_id.in_(ids), VideoSource.state == "ready")
        .order_by(Translation.id)
    )
    return format_episode_items(anime, episodes, seasons, await session.execute(stmt))


def format_episode_items(anime, episodes, seasons, rows):
    from collections import defaultdict

    by_episode = defaultdict(dict)
    streams = defaultdict(list)
    for season, number, quality, codes, tr in rows:
        episode_id = (1 if season in seasons else season, number)
        streams[episode_id].append((quality, codes))
        if tr:
            by_episode[episode_id][tr.id] = translation_out(tr)
    result = []
    seen = set()
    for ep in episodes:
        if (ep.season, ep.number) in seen:
            continue
        seen.add((ep.season, ep.number))
        episode_id = (1 if ep.season in seasons else ep.season, ep.number)
        item = episode_out(ep)
        for key in ("is_blocked_by_geo", "is_blocked_by_copyrights"):
            item.setdefault(key, (anime.info or {}).get(key))
        for key in ("duration", "description", "preview_url", "opening", "ending", "recap"):
            item.setdefault(key, None)
        qualities = set(item.get("available_qualities", []))
        for quality, codes in streams[episode_id]:
            if quality:
                qualities.add(quality)
            for key in ("opening", "ending", "recap"):
                item[key] = item[key] or (codes or {}).get(key)
        item["available_qualities"] = sorted(qualities)
        item["available_translations"] = list(by_episode[episode_id].values())
        result.append(item)
    return result
