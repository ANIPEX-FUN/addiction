from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from app.domain.models import (
    Anime,
    AnimeExternalId,
    AnimeTitle,
    Episode,
    ScheduleEntry,
    SourceState,
    Translation,
    UpdateEntry,
    VideoSource,
)


def _score(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def anime_list_item(anime: Anime) -> dict[str, Any]:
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
        "score": _score(anime.score),
        "poster_url": anime.poster_url,
        "genres": list(anime.genres or []),
    }


def anime_detail(
    anime: Anime,
    external_ids: Iterable[AnimeExternalId],
    titles: Iterable[AnimeTitle],
) -> dict[str, Any]:
    item = anime_list_item(anime)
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
    }


def translation_out(translation: Translation) -> dict[str, Any]:
    return {
        "id": translation.id,
        "source": translation.source,
        "translation_id": translation.translation_id,
        "name": translation.name,
        "type": translation.type,
        "player": translation.player,
        "series_from": translation.series_from,
        "series_to": translation.series_to,
    }


def stream_out(video: VideoSource, translation: Translation | None) -> dict[str, Any]:
    return {
        "id": video.id,
        "source": video.source,
        "kind": video.kind,
        "quality": video.quality,
        "url": video.url,
        "headers": video.headers or {},
        "timecodes": video.timecodes,
        "translation": (
            {
                "id": translation.id,
                "source": translation.source,
                "translation_id": translation.translation_id,
                "name": translation.name,
                "type": translation.type,
                "player": translation.player,
            }
            if translation is not None
            else None
        ),
        "resolved_at": video.resolved_at,
        "expires_at": video.expires_at,
    }


def schedule_out(entry: ScheduleEntry, anime: Anime | None) -> dict[str, Any]:
    return {
        "id": entry.id,
        "anime_id": entry.anime_id,
        "source": entry.source,
        "external_id": entry.external_id,
        "title": entry.title,
        "air_at": entry.air_at,
        "episode_number": entry.episode_number,
        "anime_title": (anime.title_ru or anime.title_en or anime.title_jp) if anime is not None else None,
        "anime_poster_url": anime.poster_url if anime is not None else None,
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
