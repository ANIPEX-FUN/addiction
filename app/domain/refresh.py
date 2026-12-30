from __future__ import annotations

from collections.abc import Iterable

from app.domain.models import AnimeExternalId
from app.workers.queue import SOURCE_JOB_KINDS

SYNC_ANIME_SOURCES: tuple[str, ...] = ("shikimori", "aniliberty", "animego", "kodik")
SYNC_SCHEDULE_SOURCES: tuple[str, ...] = ("shikimori", "aniliberty", "animego", "kodik", "anilist")
SYNC_UPDATES_SOURCES: tuple[str, ...] = ("shikimori", "aniliberty", "animego")
REMOTE_SEARCH_SOURCES = tuple(source for source, kinds in SOURCE_JOB_KINDS.items() if "remote_search" in kinds)


def supports(kind: str, source: str) -> bool:
    return kind in SOURCE_JOB_KINDS.get(source, frozenset())


def pick_source(kind: str, preferred: str | None, candidates: Iterable[str], fallback: str) -> str:
    ordered: list[str] = []
    if preferred:
        ordered.append(preferred)
    ordered.extend(candidates)
    for source in ordered:
        if source and supports(kind, source):
            return source
    if supports(kind, fallback):
        return fallback
    # fallback должен поддерживать kind; это инвариант кода, а не пользователя.
    raise ValueError(f"No source supports job kind {kind!r}")


def sync_anime_request(
    anime_id: int,
    external_ids: Iterable[AnimeExternalId],
    *,
    preferred_source: str | None = None,
) -> tuple[str, dict]:
    """Выбирает источник для обновления карточки и формирует payload задачи."""
    ids = list(external_ids)
    source = pick_source(
        "sync_anime",
        preferred_source,
        (item.source for item in ids),
        "shikimori",
    )
    payload: dict = {"anime_id": anime_id}
    for item in ids:
        if item.source == source:
            payload["external_id"] = item.external_id
            if item.id_type:
                payload["id_type"] = item.id_type
            break
    return source, payload


def parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]
