"""Нормализованные сущности-кандидаты и запись данных в PostgreSQL.

Все функции принимают ``AsyncSession`` и не коммитят транзакцию: коммит делает
handler очереди после успешной записи ``raw_snapshots`` + сущностей +
``data_freshness`` + ``source_state.last_success_at``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.adaptive import interval
from app.domain.airing import apply_airing
from app.domain.freshness import ensure_utc, utcnow
from app.domain.genres import normalize
from app.domain.models import (
    Anime,
    AnimeExternalId,
    AnimeTitle,
    DataFreshness,
    Episode,
    RawSnapshot,
    ScheduleEntry,
    SourceState,
    Translation,
    UpdateEntry,
)
from app.domain.posters import best_poster
from app.domain.ratings import SOURCES, anipex_score, score_votes
from app.ingestion.contracts import RawSnapshotRecord
from app.ingestion.identity import SINGLE, match_import
from app.ingestion.identity import key as identity_key
from app.ingestion.streams import Stream, save_streams

# Политика свежести (architecture.md, раздел 6.3).
STALE_ANIME = timedelta(days=14)
STALE_EPISODES = timedelta(days=7)
STALE_TRANSLATIONS = timedelta(days=7)
FRESH_SCHEDULE = timedelta(minutes=15)
STALE_SCHEDULE = timedelta(hours=2)
FRESH_UPDATES = timedelta(minutes=15)
STALE_UPDATES = timedelta(hours=2)
FRESH_SEASON = timedelta(minutes=15)
STALE_SEASON = timedelta(hours=2)
FRESH_CATALOG = timedelta(days=7)
STALE_CATALOG = timedelta(days=30)

ANIME_COLUMNS: frozenset[str] = frozenset(
    {
        "slug",
        "title_ru",
        "title_en",
        "title_jp",
        "kind",
        "status",
        "year",
        "released_on",
        "season",
        "episodes_total",
        "episode_duration",
        "description",
        "poster_url",
        "genres",
        "studios",
    }
)


@dataclass(frozen=True)
class NormalizedExternalId:
    source: str
    external_id: str
    id_type: str = "id"
    url: str | None = None


@dataclass(frozen=True)
class NormalizedTitle:
    title: str
    lang: str = "ru"
    kind: str = "main"


@dataclass
class NormalizedAnime:
    fields: dict[str, Any] = field(default_factory=dict)
    external_ids: list[NormalizedExternalId] = field(default_factory=list)
    titles: list[NormalizedTitle] = field(default_factory=list)


@dataclass(frozen=True)
class NormalizedEpisode:
    number: int
    title: str | None = None
    air_date: date | None = None
    is_released: bool = False
    season: int = 1
    info: dict = field(default_factory=dict)
    is_synthetic: bool = False
    scheduled: bool = False


@dataclass(frozen=True)
class NormalizedTranslation:
    translation_id: str
    name: str | None = None
    type: str | None = None
    player: str | None = None
    series_from: int | None = None
    series_to: int | None = None
    source: str | None = None


@dataclass(frozen=True)
class NormalizedScheduleEntry:
    external_id: str
    title: str | None
    air_at: datetime
    episode_number: int = 0


@dataclass(frozen=True)
class NormalizedUpdate:
    external_id: str
    kind: str
    title: str | None
    url: str | None
    published_at: datetime


@dataclass
class AnimeBundle:
    source: str
    anime: NormalizedAnime
    episodes: list[NormalizedEpisode] = field(default_factory=list)
    translations: list[NormalizedTranslation] | None = None
    updates: list[NormalizedUpdate] = field(default_factory=list)
    streams: list[Stream] = field(default_factory=list)
    replace_translations: bool = True
    schedule_entries: list[NormalizedScheduleEntry] = field(default_factory=list)


async def write_raw_snapshots(session: AsyncSession, snapshots: list[RawSnapshotRecord]) -> int:
    if not snapshots:
        return 0
    rows = [
        {
            "source": snap.source,
            "operation": snap.operation,
            "params_hash": snap.params_hash,
            "source_url": snap.source_url,
            "http_status": snap.http_status,
            "payload": snap.payload,
            "payload_bytes": snap.payload_bytes,
            "content_hash": snap.content_hash,
            "fetched_at": snap.fetched_at,
            "expires_at": snap.expires_at,
        }
        for snap in snapshots
    ]
    await session.execute(pg_insert(RawSnapshot.__table__).values(rows))
    return len(rows)


async def set_freshness(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_key: str,
    source: str,
    fresh_ttl: timedelta,
    stale_ttl: timedelta,
    now: datetime | None = None,
) -> None:
    current = ensure_utc(now) if now is not None else utcnow()
    stmt = (
        pg_insert(DataFreshness)
        .values(
            entity_type=entity_type,
            entity_key=entity_key,
            source=source,
            fetched_at=current,
            fresh_until=current + fresh_ttl,
            stale_until=current + stale_ttl,
            last_error=None,
            updated_at=current,
        )
        .on_conflict_do_update(
            index_elements=["entity_type", "entity_key", "source"],
            set_={
                "fetched_at": current,
                "fresh_until": current + fresh_ttl,
                "stale_until": current + stale_ttl,
                "last_error": None,
                "updated_at": current,
            },
        )
    )
    await session.execute(stmt)


async def set_anime_freshness(
    session: AsyncSession,
    *,
    anime_id: int,
    source: str,
    now: datetime | None = None,
) -> None:
    current = ensure_utc(now) if now is not None else utcnow()
    anime = await session.get(Anime, anime_id)
    ttl = interval(anime, current.date())
    for kind, stale in (("anime", STALE_ANIME), ("episodes", STALE_EPISODES), ("translations", STALE_TRANSLATIONS)):
        await set_freshness(
            session,
            entity_type=kind,
            entity_key=str(anime_id),
            source=source,
            fresh_ttl=ttl,
            stale_ttl=max(stale, ttl + timedelta(days=1)),
            now=current,
        )


async def _lock_external_ids(session: AsyncSession, external_ids: list[NormalizedExternalId]) -> None:
    if not external_ids:
        return
    for identity in external_ids:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key)::bigint)"),
            {"key": f"{identity.source}:{identity.external_id}"},
        )


async def _resolve_anime_id(
    session: AsyncSession,
    external_ids: list[NormalizedExternalId],
) -> int | None:
    if not external_ids:
        return None
    conditions = [
        and_(
            AnimeExternalId.source == ext.source,
            AnimeExternalId.external_id == ext.external_id,
        )
        for ext in external_ids
    ]
    owners = list(await session.scalars(select(AnimeExternalId.anime_id).where(or_(*conditions)).distinct().limit(2)))
    if len(owners) > 1:
        raise ValueError("External IDs belong to different anime records")
    return owners[0] if owners else None


async def upsert_anime_bundle(
    session: AsyncSession,
    bundle: AnimeBundle,
    *,
    match_titles: bool = True,
    now: datetime | None = None,
) -> int:
    """Создаёт или обновляет аниме со связями; возвращает внутренний ``anime.id``."""
    current = ensure_utc(now) if now is not None else utcnow()
    normalized = bundle.anime
    external_ids = sorted(
        {ext for ext in normalized.external_ids if ext.external_id},
        key=lambda item: (item.source, item.id_type, item.external_id),
    )
    await _lock_external_ids(session, external_ids)
    anime_id = await _resolve_anime_id(session, external_ids)
    if anime_id is not None:
        # Never attach a second provider identity to an existing release by a different anchor.
        incoming = {r.source: r.external_id for r in external_ids if r.source in SINGLE}
        if incoming and len(external_ids) > 1:
            owned = await session.execute(
                select(AnimeExternalId.source, AnimeExternalId.external_id).where(
                    AnimeExternalId.anime_id == anime_id, AnimeExternalId.source.in_(incoming)
                )
            )
            existing_refs = set(owned)
            if any((source, incoming[source]) not in existing_refs for source, _ in existing_refs):
                raise ValueError("Conflicting provider identity for anime")
    if match_titles and anime_id is None and normalized.fields.get("year"):
        names = {identity_key(normalized.fields.get(k)) for k in ("title_ru", "title_en", "title_jp")}
        for name in sorted(names - {""}):
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 18))"), {"name": name})
        anime_id = await match_import(session, normalized.fields, external_ids, normalized.titles)
    fields = {key: value for key, value in normalized.fields.items() if key in ANIME_COLUMNS}

    if bundle.source == "animego" and fields.get("kind") == "tv" and fields.get("status") in (None, "anons"):
        if fields.get("episodes_total") == 1:
            fields.pop("episodes_total")
    if slug := fields.get("slug"):
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:slug, 19))"), {"slug": slug})
        owner = await session.scalar(select(Anime.id).where(Anime.slug == slug))
        if owner is not None and owner != anime_id:
            # A slug is a display URL, never proof of identity.
            fields.pop("slug")
    airing = {k: fields.pop(k, None) for k in ("year", "status", "released_on")}
    info = dict(normalized.fields.get("info") or {})
    airing["aired_on"] = info.pop("aired_on", None)
    genres = fields.pop("genres", None)
    poster = fields.pop("poster_url", None)
    if anime_id is None:
        anime = Anime(**{key: value for key, value in fields.items() if value is not None})
        session.add(anime)
        await session.flush()
        anime_id = int(anime.id)
    else:
        anime = await session.get(Anime, anime_id, with_for_update=True, populate_existing=True)
        if anime is None:
            # A concurrent catalog merge may have moved this identity while we waited.
            raise RuntimeError("Anime changed during import, retry the transaction")
        else:
            # AnimeGO counts trailer slots before a TV premiere.
            if bundle.source == "animego" and anime.status == "anons" and anime.kind == "tv":
                fields.pop("episodes_total", None)
            changed = False
            for key, value in fields.items():
                if value is None or value == "" or value == []:
                    continue
                if key == "slug" and anime.slug:
                    continue
                if getattr(anime, key) != value:
                    setattr(anime, key, value)
                    changed = True
            if changed:
                anime.updated_at = current
                await session.flush()
    assert anime_id is not None
    apply_airing(anime, bundle.source, airing, current.date())
    await session.flush()
    await merge_catalog(session, anime_id, bundle.source, genres, poster)
    if info:
        await merge_info(session, anime_id, info)

    for ext in external_ids:
        existing = await session.scalar(
            select(AnimeExternalId)
            .where(
                AnimeExternalId.source == ext.source,
                AnimeExternalId.id_type == ext.id_type,
                AnimeExternalId.external_id == ext.external_id,
            )
            .limit(1)
        )
        if existing is None:
            duplicate = await session.scalar(
                select(AnimeExternalId)
                .where(
                    AnimeExternalId.source == ext.source,
                    AnimeExternalId.external_id == ext.external_id,
                )
                .limit(1)
            )
            if duplicate is not None:
                continue
            session.add(
                AnimeExternalId(
                    anime_id=anime_id,
                    source=ext.source,
                    external_id=ext.external_id,
                    id_type=ext.id_type,
                    url=ext.url,
                )
            )
        elif existing.anime_id == anime_id and ext.url and existing.url != ext.url:
            existing.url = ext.url
            existing.updated_at = current

    await session.flush()
    seen_titles: set[tuple[str, str, str]] = set()
    for title in normalized.titles:
        clean = (title.title or "").strip()
        if not clean:
            continue
        key = (clean, title.lang, title.kind)
        if key in seen_titles:
            continue
        seen_titles.add(key)
        await session.execute(
            pg_insert(AnimeTitle)
            .values(anime_id=anime_id, title=clean, lang=title.lang, kind=title.kind)
            .on_conflict_do_nothing(index_elements=["anime_id", "title", "lang", "kind"])
        )

    if bundle.episodes:
        deduped: dict[tuple[int, int], NormalizedEpisode] = {}
        for episode in bundle.episodes:
            if episode.number is None or episode.number < 0:
                continue
            # A total alone does not establish a future episode or its date.
            if episode.is_synthetic and not episode.is_released and not episode.scheduled:
                continue
            key = (episode.season, episode.number)
            if key not in deduped or not episode.is_synthetic:
                deduped[key] = episode
        if deduped:
            rows = [
                {
                    "anime_id": anime_id,
                    "season": ep.season,
                    "number": ep.number,
                    "title": ep.title,
                    "air_date": ep.air_date,
                    "info": ep.info,
                    "is_released": bool(ep.is_released),
                    "is_synthetic": ep.is_synthetic,
                    "created_at": current,
                    "updated_at": current,
                }
                for ep in deduped.values()
            ]
            stmt = pg_insert(Episode).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=["anime_id", "season", "number"],
                set_={
                    "info": Episode.info.op("||")(stmt.excluded.info),
                    "title": func.coalesce(stmt.excluded.title, Episode.title),
                    "air_date": case(
                        (
                            and_(stmt.excluded.is_synthetic, Episode.is_synthetic.is_not(True)),
                            func.coalesce(Episode.air_date, stmt.excluded.air_date),
                        ),
                        else_=func.coalesce(stmt.excluded.air_date, Episode.air_date),
                    ),
                    "is_synthetic": and_(Episode.is_synthetic, stmt.excluded.is_synthetic),
                    "is_released": or_(Episode.is_released, stmt.excluded.is_released),
                    "updated_at": current,
                },
            )
            await session.execute(stmt)

    translations = [item for item in (bundle.translations or []) if item.translation_id]
    if bundle.translations is not None:
        # Для каждого источника, который «владеет» переводами в этом bundle,
        # приводим набор строк к текущему снимку источника.
        by_source: dict[str, list[NormalizedTranslation]] = {}
        for item in translations:
            owner = item.source or bundle.source
            by_source.setdefault(owner, []).append(item)
        owners = set(by_source.keys())
        owners.add(bundle.source)
        for owner in owners:
            items = by_source.get(owner, [])
            ids: list[str] = []
            for item in items:
                ids.append(item.translation_id)
                tstmt = pg_insert(Translation).values(
                    anime_id=anime_id,
                    source=owner,
                    translation_id=item.translation_id,
                    name=item.name,
                    type=item.type,
                    player=item.player,
                    series_from=item.series_from,
                    series_to=item.series_to,
                    created_at=current,
                    updated_at=current,
                )
                tstmt = tstmt.on_conflict_do_update(
                    index_elements=["anime_id", "source", "translation_id"],
                    set_={
                        "name": tstmt.excluded.name,
                        "type": tstmt.excluded.type,
                        "player": tstmt.excluded.player,
                        "series_from": tstmt.excluded.series_from,
                        "series_to": tstmt.excluded.series_to,
                        "updated_at": current,
                    },
                )
                await session.execute(tstmt)
            delete_stmt = delete(Translation).where(
                Translation.anime_id == anime_id,
                Translation.source == owner,
            )
            if ids:
                delete_stmt = delete_stmt.where(Translation.translation_id.not_in(ids))
            if bundle.replace_translations:
                await session.execute(delete_stmt)

    await save_streams(session, bundle.source, anime_id, bundle.streams, current)
    return int(anime_id)


async def replace_schedule_entries(
    session: AsyncSession,
    *,
    source: str,
    entries: list[tuple[int | None, NormalizedScheduleEntry]],
    now: datetime | None = None,
) -> int:
    """Полностью заменяет расписание источника (снимок источника целиком)."""
    current = ensure_utc(now) if now is not None else utcnow()
    await session.execute(delete(ScheduleEntry).where(ScheduleEntry.source == source))
    seen: set[tuple[str, datetime, int]] = set()
    rows: list[dict[str, Any]] = []
    for anime_id, entry in entries:
        air_at = ensure_utc(entry.air_at)
        key = (entry.external_id, air_at, int(entry.episode_number))
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "anime_id": anime_id,
                "source": source,
                "external_id": entry.external_id,
                "title": entry.title,
                "air_at": air_at,
                "episode_number": int(entry.episode_number),
                "created_at": current,
                "updated_at": current,
            }
        )
    if rows:
        await session.execute(pg_insert(ScheduleEntry).values(rows))
    return len(rows)


async def upsert_updates(
    session: AsyncSession,
    *,
    source: str,
    entries: list[tuple[int | None, NormalizedUpdate]],
) -> int:
    if not entries:
        return 0
    deduped: dict[str, tuple[int | None, NormalizedUpdate]] = {}
    for anime_id, entry in entries:
        deduped[entry.external_id] = (anime_id, entry)
    rows = [
        {
            "anime_id": anime_id,
            "source": source,
            "external_id": entry.external_id,
            "kind": entry.kind,
            "title": entry.title,
            "url": entry.url,
            "published_at": ensure_utc(entry.published_at),
        }
        for anime_id, entry in deduped.values()
    ]
    stmt = pg_insert(UpdateEntry).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["source", "external_id"],
        set_={
            "anime_id": func.coalesce(stmt.excluded.anime_id, UpdateEntry.anime_id),
            "kind": stmt.excluded.kind,
            "title": stmt.excluded.title,
            "url": stmt.excluded.url,
            "published_at": func.least(UpdateEntry.published_at, stmt.excluded.published_at),
        },
    )
    await session.execute(stmt)
    return len(rows)


async def mark_source_success(
    session: AsyncSession,
    source: str,
    *,
    now: datetime | None = None,
) -> None:
    current = ensure_utc(now) if now is not None else utcnow()
    await session.execute(
        update(SourceState)
        .where(SourceState.source == source)
        .values(
            last_success_at=current,
            last_error=None,
            updated_at=current,
        )
    )


async def mark_source_error(
    session: AsyncSession,
    source: str,
    error: str,
    *,
    now: datetime | None = None,
) -> None:
    current = ensure_utc(now) if now is not None else utcnow()
    await session.execute(
        update(SourceState)
        .where(SourceState.source == source)
        .values(last_error=(error or "unknown error")[:2000], updated_at=current)
    )


__all__ = [
    "ANIME_COLUMNS",
    "AnimeBundle",
    "FRESH_CATALOG",
    "FRESH_SCHEDULE",
    "FRESH_SEASON",
    "FRESH_UPDATES",
    "NormalizedAnime",
    "NormalizedEpisode",
    "NormalizedExternalId",
    "NormalizedScheduleEntry",
    "NormalizedTitle",
    "NormalizedTranslation",
    "NormalizedUpdate",
    "STALE_ANIME",
    "STALE_CATALOG",
    "STALE_EPISODES",
    "STALE_SCHEDULE",
    "STALE_SEASON",
    "STALE_TRANSLATIONS",
    "STALE_UPDATES",
    "mark_source_error",
    "mark_source_success",
    "replace_schedule_entries",
    "set_anime_freshness",
    "set_freshness",
    "upsert_anime_bundle",
    "upsert_updates",
    "write_raw_snapshots",
]


async def merge_info(session, anime_id, info):
    patch = {k: v for k, v in info.items() if v is not None}
    if not patch:
        return
    # Serialize provider updates and read the latest committed metadata even
    # when the session already contains this anime.
    current = (
        await session.execute(select(Anime.info, Anime.score).where(Anime.id == anime_id).with_for_update())
    ).one_or_none()
    if current is None:
        return
    for key in ("score_stats", "screenshots", "trailers", "kodik_screenshots"):
        if patch.get(key) == [] and current.info.get(key):
            patch.pop(key)
    merged = {**current.info, **patch}
    score = anipex_score(merged) if any(f"score_{s}" in merged for s in SOURCES) else current.score
    if merged == current.info and score == current.score:
        return
    await session.execute(
        update(Anime)
        .where(Anime.id == anime_id)
        .values(
            info=merged,
            score=score,
            score_votes=score_votes(merged),
            updated_at=utcnow() if score != current.score else Anime.updated_at,
        )
    )


async def merge_catalog(session, anime_id, source, genres=None, poster=None):
    if not genres and not poster and source != "legacy":
        return
    row = (
        await session.execute(
            select(Anime.info, Anime.genres, Anime.poster_url).where(Anime.id == anime_id).with_for_update()
        )
    ).one_or_none()
    if row is None:
        # A concurrent merge retired this ID while the provider request was in flight.
        return
    info = dict(row.info or {})
    by_source = dict(info.get("genres_by_source") or {})
    if not by_source and row.genres:
        by_source["legacy"] = normalize(row.genres)
    if genres:
        by_source[source] = normalize(genres)
    if by_source:
        info["genres_by_source"] = by_source
    posters = dict(info.get("posters_by_source") or {})
    if row.poster_url and not posters:
        posters["legacy"] = row.poster_url
    if poster and isinstance(poster, str) and poster.startswith("https://") and "missing_original" not in poster:
        if (
            poster not in posters.values()
            and poster not in (info.get("poster_sizes") or {})
            and info.get("poster_checked")
        ):
            info.pop("poster_checked")
        posters[source] = poster
    if posters:
        info["posters_by_source"] = posters
    values = normalize(g for items in by_source.values() for g in items)
    best = best_poster(info, row.poster_url)
    if (info, values, best) != (row.info, row.genres, row.poster_url):
        await session.execute(
            update(Anime).where(Anime.id == anime_id).values(info=info, genres=values, poster_url=best)
        )
