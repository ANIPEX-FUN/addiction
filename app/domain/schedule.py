"""Resolve overlapping calendars before applying the requested date window."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from app.domain.models import Anime, ScheduleEntry
from app.ingestion.adapters._helpers import clean_int, parse_datetime
from app.ingestion.identity import key as name_key

PRIORITY = {"shikimori": 0, "anilist": 1, "kodik": 2, "animego": 3, "catalog": 4}


@dataclass
class Event:
    entry: ScheduleEntry
    anime: Anime | None
    release_type: str
    time_precision: str
    sources: list[str]
    warnings: list[str]


def card_entry(anime, now):
    info = anime.info or {}
    at = parse_datetime(info.get("next_episode_at"))
    aired = clean_int(info.get("episodes_aired"))
    if not at or at < now or aired is None or aired < 0 or anime.status not in ("ongoing", "anons"):
        return None
    return ScheduleEntry(
        id=-anime.id,
        anime_id=anime.id,
        external_id=str(anime.id),
        source="catalog",
        title=anime.title_ru or anime.title_en or anime.title_jp,
        air_at=at,
        episode_number=aired + 1,
    )


def valid_episode(entry, anime):
    # Kodik returns next_episode_at even for broadcasts overdue at fetch time.
    if entry.source == "kodik" and entry.updated_at and entry.air_at < entry.updated_at:
        return False
    total = anime.episodes_total if anime else None
    return entry.episode_number > 0 and (not total or total < 0 or entry.episode_number <= total)


def episode_key(anime, number):
    if anime and anime.title_ru and anime.year and anime.kind in ("tv", "ona"):
        return name_key(anime.title_ru), anime.year, number
    return None


def resolve(rows, start: datetime, end: datetime, release_type=None, *, anchored=()):
    events = {}
    by_episode = defaultdict(dict)
    for entry, anime in rows:
        if entry.source in ("shikimori", "anilist", "kodik") and valid_episode(entry, anime):
            if signature := episode_key(anime, entry.episode_number):
                by_episode[signature][entry.anime_id] = anime
    for entry, anime in sorted(rows, key=lambda pair: PRIORITY.get(pair[0].source, 5)):
        dub = entry.source == "aniliberty"
        kind = "dub" if dub else "original"
        if release_type and kind != release_type:
            continue
        number = entry.episode_number
        if not valid_episode(entry, anime):
            continue
        warnings = []
        if anime and not dub:
            if anime.status in ("released", "finished"):
                warnings.append("completed_title")
            if anime.status == "anons" and number > 1:
                warnings.append("unreleased_title")
        identity = entry.anime_id or (entry.source, entry.external_id)
        # AnimeGO groups TV and web series together. Only collapse matching broadcasts,
        # never move the underlying media or override conflicting catalog identities.
        if entry.source == "animego" and anime and entry.anime_id not in anchored:
            matches = by_episode.get(episode_key(anime, number), {})
            if len(matches) == 1:
                target, main = next(iter(matches.items()))
                candidate = events.get((kind, target, number))
                if candidate and (
                    abs((entry.air_at - candidate.entry.air_at).total_seconds()) <= 86400
                    or name_key(main.title_en) == name_key(anime.title_en) != ""
                ):
                    identity = target
        key = (kind, identity, number)
        if key in events:
            event = events[key]
            if entry.source not in event.sources:
                event.sources.append(entry.source)
            if event.entry.air_at != entry.air_at and "different_times" not in event.warnings:
                event.warnings.append("different_times")
            continue
        precision = "source"
        if entry.source == "animego":
            precision = "day"
        elif entry.source == "catalog" or (dub and entry.air_at > entry.updated_at):
            precision = "estimated"
        events[key] = Event(entry, anime, kind, precision, [entry.source], warnings)
    return sorted(
        (e for e in events.values() if start <= e.entry.air_at <= end), key=lambda e: (e.entry.air_at, e.entry.id)
    )


async def unscheduled_premieres(session, items, now):
    announced = {a.id for a in items if a.status == "anons"}
    if not announced:
        return set()
    timed = await session.scalars(
        select(ScheduleEntry.anime_id).where(
            ScheduleEntry.anime_id.in_(announced),
            ScheduleEntry.source.in_(("shikimori", "anilist", "kodik")),
            ScheduleEntry.episode_number == 1,
            ScheduleEntry.air_at >= now,
        )
    )
    return announced.difference(timed)
