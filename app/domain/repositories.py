"""Чтение данных из PostgreSQL.

Здесь только SELECT-запросы: API не изменяет нормализованные сущности, кроме
постановки задач в очередь (это делает freshness-слой).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Float, Integer, case, exists, func, literal_column, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ALL_SOURCES
from app.domain.freshness import ensure_utc, utcnow
from app.domain.genres import TREE, normalize, variants
from app.domain.models import (
    Anime,
    AnimeExternalId,
    AnimeStudio,
    AnimeTitle,
    Episode,
    ScheduleEntry,
    SourceState,
    Studio,
    Translation,
    UpdateEntry,
    VideoSource,
)
from app.domain.schedule import Event, card_entry, resolve, valid_episode
from app.domain.translations import studio_matches

CATALOG_SORTS = ("popular", "score", "year", "updated", "title")


async def get_anime(session: AsyncSession, ref: int | str) -> Anime | None:
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        anime = await session.get(Anime, int(ref))
        if anime:
            return anime
        target = await session.scalar(text("SELECT anime_id FROM anime_redirects WHERE old_id=:id"), {"id": int(ref)})
        return await session.get(Anime, target) if target else None
    if not isinstance(ref, str) or not ref.strip():
        return None
    stmt = select(Anime).where(Anime.slug == ref.strip()).limit(1)
    anime = (await session.scalars(stmt)).first()
    if anime:
        return anime
    target = await session.scalar(text("SELECT anime_id FROM anime_redirects WHERE old_slug=:slug"), {"slug": ref.strip()})
    return await session.get(Anime, target) if target else None


async def get_anime_by_external(
    session: AsyncSession,
    source: str,
    external_id: str,
    *,
    id_type: str | None = None,
) -> Anime | None:
    stmt = (
        select(Anime)
        .join(AnimeExternalId, AnimeExternalId.anime_id == Anime.id)
        .where(AnimeExternalId.source == source, AnimeExternalId.external_id == external_id)
    )
    if id_type is not None:
        stmt = stmt.where(AnimeExternalId.id_type == id_type)
    stmt = stmt.order_by(AnimeExternalId.id).limit(1)
    return (await session.scalars(stmt)).first()


async def get_external_ids(session: AsyncSession, anime_id: int) -> list[AnimeExternalId]:
    stmt = (
        select(AnimeExternalId)
        .where(AnimeExternalId.anime_id == anime_id)
        .order_by(AnimeExternalId.source, AnimeExternalId.id_type, AnimeExternalId.external_id)
    )
    return list((await session.scalars(stmt)).all())


async def get_titles(session: AsyncSession, anime_id: int) -> list[AnimeTitle]:
    stmt = (
        select(AnimeTitle)
        .where(AnimeTitle.anime_id == anime_id)
        .order_by(AnimeTitle.kind, AnimeTitle.lang, AnimeTitle.title)
    )
    return list((await session.scalars(stmt)).all())


async def get_episodes(session: AsyncSession, anime_ids: list[int], *, season: int | None = None) -> list[Episode]:
    stmt = select(Episode).where(Episode.anime_id.in_(anime_ids))
    if season is not None:
        stmt = stmt.where(Episode.season == season)
    stmt = stmt.order_by(Episode.season, Episode.number, (Episode.anime_id == anime_ids[0]).desc(), Episode.id)
    return list((await session.scalars(stmt)).all())


async def get_episode(session: AsyncSession, anime_id: int, season: int, number: int) -> Episode | None:
    stmt = (
        select(Episode).where(Episode.anime_id == anime_id, Episode.season == season, Episode.number == number).limit(1)
    )
    return (await session.scalars(stmt)).first()


async def get_translations(session: AsyncSession, anime_ids: list[int]) -> list[Translation]:
    stmt = (
        select(Translation)
        .where(Translation.anime_id.in_(anime_ids))
        .order_by(Translation.source, Translation.name, Translation.id)
    )
    return list((await session.scalars(stmt)).all())


async def get_streams(
    session: AsyncSession,
    *,
    anime_ids: list[int],
    episode_ids: list[int],
    translation_id: int | None = None,
    source: str | None = None,
    quality: int | None = None,
    now: datetime | None = None,
) -> list[tuple[VideoSource, Translation | None]]:
    current = ensure_utc(now) if now is not None else utcnow()
    stmt = (
        select(VideoSource, Translation)
        .outerjoin(Translation, VideoSource.translation_id == Translation.id)
        .where(
            VideoSource.anime_id.in_(anime_ids),
            VideoSource.episode_id.in_(episode_ids),
            VideoSource.state == "ready",
            VideoSource.source.in_((*ALL_SOURCES, "anilib", "dreamcast", "anixart", "alloha", "animedia")),
            or_((VideoSource.kind == "embed") & VideoSource.expires_at.is_(None), VideoSource.expires_at > current),
        )
    )
    if translation_id is not None:
        stmt = stmt.where(VideoSource.translation_id == translation_id)
    if source in {"aksor", "cdnvideohub", "cvh", "alloha", "animedia", "sibnet", "sovetromantica", "vk", "vkvideo"}:
        providers = {"vk", "vkvideo"} if source in ("vk", "vkvideo") else {source}
        if source in ("cvh", "cdnvideohub"):
            providers = {"cdnvideohub", "cvh"}
        stmt = stmt.where(
            or_(VideoSource.source == source, *(VideoSource.stream_key.endswith(":" + name) for name in providers))
        )
    elif source is not None:
        stmt = stmt.where(VideoSource.source == source)
    if quality is not None:
        stmt = stmt.where(or_(VideoSource.quality == quality, VideoSource.kind == "embed"))
    stmt = stmt.order_by(
        VideoSource.stream_key.endswith(":sibnet"),
        VideoSource.kind,
        VideoSource.quality.desc().nullslast(),
        VideoSource.id,
    )
    rows = (await session.execute(stmt)).all()
    return [(row[0], row[1]) for row in rows]


def _completed_by_today():
    # Filter before counting and slicing even for historical or imported rows.
    today = utcnow().date()
    return (
        or_(Anime.year.is_(None), Anime.year <= today.year),
        or_(Anime.released_on.is_(None), Anime.released_on <= today),
        func.coalesce(Anime.premiere_iso, "") <= today.isoformat(),
    )


async def search_anime(
    session: AsyncSession,
    *,
    q: str,
    limit: int,
    offset: int,
    kind: str | None = None,
    status: str | None = None,
    year: int | None = None,
    source: str | None = None,
) -> tuple[list[Anime], int]:
    query = q.strip()
    if not query:
        return [], 0
    # Settings are scoped to this transaction and reset when returned to the pool.
    await session.execute(text("SET LOCAL statement_timeout = 0"))
    await session.execute(text("SET LOCAL jit = off"))
    await session.execute(text("SET LOCAL random_page_cost = 1.1"))
    await session.execute(text("SET LOCAL plan_cache_mode = force_custom_plan"))
    folded = await session.scalar(select(func.search_key(query)))
    if not folded:
        return [], 0
    # A shared prefix alone (e.g. "magicheskaya") is weak evidence for a long
    # title. Short misspellings have fewer trigrams to spare.
    if len(folded) >= 6:
        await session.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.40"))
    # Aggregate aliases before fetching the much wider anime rows. Punctuation,
    # spaces and transliteration are normalized in the indexed column.
    fuzzy = "OR folded % :q" if len(folded) >= 4 else ""
    # Keep explicit source and metadata filters authoritative. Otherwise map
    # secondary rows only to a single unambiguous Shikimori work of the same year.
    combine = not (source or kind or status or year is not None)
    canonical = """
        , candidates AS MATERIALIZED (
            SELECT m.anime_id, a.year, a.kind, n.folded,
                EXISTS(SELECT 1 FROM anime_external_ids e
                       WHERE e.anime_id = m.anime_id AND e.source = 'shikimori') AS primary_id
            FROM matches m JOIN anime a ON a.id = m.anime_id
            JOIN search_names n ON n.anime_id = m.anime_id AND n.slot IN (-1,-2,-3)
            WHERE a.year IS NOT NULL AND length(n.folded) >= 4
        ), equivalents AS (
            SELECT s.anime_id, min(p.anime_id) AS canonical_id
            FROM candidates s JOIN candidates p USING (year,folded)
            WHERE NOT s.primary_id AND p.primary_id
              AND (s.kind IS NULL OR p.kind IS NULL OR p.kind=s.kind)
            GROUP BY s.anime_id HAVING count(DISTINCT p.anime_id)=1
        )
        SELECT coalesce(e.canonical_id,m.anime_id) AS anime_id,
               min(m.tier) AS tier, max(m.relevance) AS relevance
        FROM matches m LEFT JOIN equivalents e USING(anime_id)
        GROUP BY coalesce(e.canonical_id,m.anime_id)
    """ if combine else "SELECT * FROM matches"
    ranked = (
        text(f"""
            WITH matches AS MATERIALIZED (
            SELECT anime_id, min(CASE WHEN lower(name) = lower(:original) THEN 0
                WHEN folded = :q THEN 1 WHEN folded LIKE :prefix THEN 2
                WHEN folded LIKE :part THEN 3 ELSE 4 END) AS tier,
                max(similarity(folded, :q)) AS relevance
            FROM search_names
            WHERE folded LIKE :part {fuzzy}
            GROUP BY anime_id
            ) {canonical}
        """)
        .bindparams(original=query, q=folded, prefix=folded + "%", part="%" + folded + "%")
        .columns(anime_id=BigInteger, tier=Integer, relevance=Float)
        .cte("ranked")
        .prefix_with("MATERIALIZED")
    )
    conditions: list[Any] = [Anime.id == ranked.c.anime_id]

    if kind:
        conditions.append(Anime.kind == kind)
    if status:
        conditions.append(Anime.status == status)
        if status in ("released", "finished"):
            conditions.extend(_completed_by_today())
    if year is not None:
        conditions.append(Anime.year == year)
    if source:
        conditions.append(
            exists(
                select(AnimeExternalId.id).where(
                    AnimeExternalId.anime_id == Anime.id,
                    AnimeExternalId.source == source,
                )
            )
        )

    stmt = (
        select(Anime, func.count().over())
        .where(*conditions)
        .order_by(ranked.c.tier, ranked.c.relevance.desc(), Anime.score.desc().nullslast(), Anime.id)
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).all()
    if rows:
        return [row[0] for row in rows], int(rows[0][1])
    if not offset:
        return [], 0
    total_stmt = select(func.count()).select_from(Anime).where(*conditions)
    return [], int((await session.scalar(total_stmt)) or 0)


def _rating_order():
    # Fixed catalog mean (6.77 rounded) keeps ranks stable across filters and pages.
    today = utcnow().date()
    started = (
        func.lower(func.coalesce(Anime.status, "")).in_(("ongoing", "released", "finished"))
        & or_(Anime.year.is_(None), Anime.year <= today.year)
        & (func.coalesce(Anime.premiere_iso, "") <= today.isoformat())
    )
    votes = Anime.score_votes
    prior_votes = 5000
    weighted = (Anime.score * votes + 6.8 * prior_votes) / (votes + prior_votes)
    # Keep announcements and unverified scores discoverable after ranked titles.
    rank = case((started & (votes > 0), weighted))
    return [rank.desc().nullslast(), started.desc(), votes.desc(), Anime.score.desc().nullslast()]


async def catalog_anime(
    session: AsyncSession,
    *,
    genres: Sequence[str] | None = None,
    types: Sequence[str] | None = None,
    seasons: Sequence[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    status=None,
    country=None,
    rating=None,
    score_min=None,
    score_max=None,
    episodes_min=None,
    episodes_max=None,
    studio=None,
    studio_id: int | None = None,
    exclusive: bool = False,
    translation=None,
    has_video=None,
    exclude_genres=(),
    sort: str = "popular",
    page: int = 1,
    limit: int = 20,
) -> tuple[list[Anime], int]:
    conditions: list[Any] = []
    if status and status.lower() in ("released", "finished"):
        conditions.extend(_completed_by_today())
    for column, value in (
        (Anime.status, status),
        (func.coalesce(Anime.info["country"].astext, Anime.info["origin"].astext), country),
        (Anime.info["rating"].astext, rating),
    ):
        if value:
            conditions.append(func.lower(column) == value.strip().lower())
    for column, lo, hi in ((Anime.score, score_min, score_max), (Anime.episodes_total, episodes_min, episodes_max)):
        if lo is not None:
            conditions.append(column >= lo)
        if hi is not None:
            conditions.append(column <= hi)
    if studio_id is not None or studio:
        selected = studio_id
        if selected is None:
            selected = select(Studio.id).where(func.lower(Studio.name) == studio.strip().lower()).scalar_subquery()
        conditions.append(Anime.id.in_(select(AnimeStudio.anime_id).where(AnimeStudio.studio_id == selected)))
        if exclusive:
            conditions.append(
                ~exists(select(1).where(AnimeStudio.anime_id == Anime.id, AnimeStudio.studio_id != selected))
            )
    if exclude_genres:
        conditions.append(
            ~exists(
                select(1)
                .select_from(func.unnest(Anime.genres).alias("g"))
                .where(
                    func.replace(func.lower(literal_column("g")), "ё", "е").in_(
                        [v for g in exclude_genres for v in variants(g)]
                    )
                )
            )
        )
    if translation:
        conditions.append(
            exists(
                select(1).where(
                    Translation.anime_id == Anime.id, studio_matches(translation)
                )
            )
        )
    if has_video is not None:
        video = exists(
            select(1).where(
                VideoSource.anime_id == Anime.id,
                VideoSource.state == "ready",
                or_(
                    VideoSource.expires_at > func.now(),
                    (VideoSource.kind == "embed") & VideoSource.expires_at.is_(None),
                ),
            )
        )
        conditions.append(video if has_video else ~video)
    if genres:
        # Жанры в источниках приходят в разном регистре ("Drama"/"drama"),
        # поэтому матчим без учёта регистра: тайтл должен содержать каждый жанр.
        for genre in dict.fromkeys(g.strip().lower() for g in genres if g and g.strip()):
            conditions.append(
                exists(
                    select(1)
                    .select_from(func.unnest(Anime.genres).alias("g"))
                    .where(func.replace(func.lower(literal_column("g")), "ё", "е").in_(variants(genre)))
                )
            )
    if types:
        conditions.append(Anime.kind.in_(list(types)))
    if seasons:
        conditions.append(Anime.season.in_(list(seasons)))
    if year_from is not None:
        conditions.append(Anime.year >= year_from)
    if year_to is not None:
        conditions.append(Anime.year <= year_to)

    total_stmt = select(func.count()).select_from(Anime)
    if conditions:
        total_stmt = total_stmt.where(*conditions)
    total = int((await session.scalar(total_stmt)) or 0)

    order_by: list[Any]
    if sort == "score":
        order_by = [*_rating_order(), Anime.id]
    elif sort == "year":
        order_by = [Anime.year.desc().nullslast(), Anime.id]
    elif sort == "updated":
        order_by = [Anime.updated_at.desc(), Anime.id]
    elif sort == "title":
        order_by = [Anime.title_ru.asc().nullslast(), Anime.id]
    else:  # popular
        order_by = [*_rating_order(), Anime.updated_at.desc(), Anime.id]

    stmt = select(Anime)
    if conditions:
        stmt = stmt.where(*conditions)
    stmt = stmt.order_by(*order_by).limit(limit).offset((page - 1) * limit)
    items = list((await session.scalars(stmt)).all())
    return items, total


async def random_anime(session: AsyncSession, limit: int) -> list[Anime]:
    stmt = select(Anime).order_by(func.random()).limit(limit)
    return list((await session.scalars(stmt)).all())


async def catalog_filters(session: AsyncSession) -> dict[str, Any]:
    genres = [
        value
        for value in (
            await session.scalars(
                text(
                    "SELECT DISTINCT g FROM anime CROSS JOIN LATERAL unnest(anime.genres) AS g "
                    "WHERE g IS NOT NULL ORDER BY g"
                )
            )
        ).all()
        if value
    ]
    studios = [
        value
        for value in (
            await session.scalars(
                text(
                    "SELECT DISTINCT s FROM anime CROSS JOIN LATERAL unnest(anime.studios) AS s "
                    "WHERE s IS NOT NULL ORDER BY s"
                )
            )
        ).all()
        if value
    ]
    kinds = [
        value for value in (await session.scalars(select(Anime.kind).distinct().order_by(Anime.kind))).all() if value
    ]
    statuses = [
        value
        for value in (await session.scalars(select(Anime.status).distinct().order_by(Anime.status))).all()
        if value
    ]
    seasons = [
        value
        for value in (await session.scalars(select(Anime.season).distinct().order_by(Anime.season))).all()
        if value
    ]
    year_min, year_max = (await session.execute(select(func.min(Anime.year), func.max(Anime.year)))).one()
    return {
        "genres": sorted(normalize(genres), key=str.casefold),
        "genre_tree": TREE,
        "studios": studios,
        "kinds": kinds,
        "statuses": statuses,
        "seasons": seasons,
        "year_min": int(year_min) if year_min is not None else None,
        "year_max": int(year_max) if year_max is not None else None,
    }


async def get_schedule(
    session: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    source: str | None = None,
    release_type: str | None = None,
) -> list[Event]:
    now = utcnow()
    stmt = (
        select(ScheduleEntry, Anime)
        .outerjoin(Anime, ScheduleEntry.anime_id == Anime.id)
        .where(ScheduleEntry.air_at >= min(start, now))
    )
    if source and source != "catalog":
        stmt = stmt.where(ScheduleEntry.source == source)
    rows = list(await session.execute(stmt.order_by(ScheduleEntry.id)))
    if source in (None, "catalog") and release_type != "dub":
        covered = {
            e.anime_id
            for e, anime in rows
            if e.source != "aniliberty" and e.air_at >= now and valid_episode(e, anime)
        }
        cards = await session.scalars(
            select(Anime).where(
                Anime.status.in_(("ongoing", "anons")),
                Anime.info["next_episode_at"].astext != "",
            )
        )
        for anime in cards:
            if anime.id not in covered and (entry := card_entry(anime, now)):
                rows.append((entry, anime))
    if source == "catalog":
        rows = [(e, a) for e, a in rows if e.source == "catalog"]
    animego_ids = {e.anime_id for e, _ in rows if e.source=="animego" and e.anime_id}
    anchored = set()
    if animego_ids and not source:
        anchored = set(await session.scalars(select(AnimeExternalId.anime_id).where(
            AnimeExternalId.anime_id.in_(animego_ids), AnimeExternalId.source.in_(("anilist","mal","shikimori"))
        )))
    return resolve(rows, start, end, release_type, anchored=anchored)


async def get_updates(
    session: AsyncSession,
    *,
    source: str | None = None,
    limit: int = 50,
) -> list[tuple[UpdateEntry, Anime | None]]:
    stmt = select(UpdateEntry, Anime).outerjoin(Anime, UpdateEntry.anime_id == Anime.id)
    if source:
        stmt = stmt.where(UpdateEntry.source == source)
    stmt = stmt.order_by(UpdateEntry.published_at.desc(), UpdateEntry.id.desc()).limit(limit)
    rows = (await session.execute(stmt)).all()
    return [(row[0], row[1]) for row in rows]


async def season_anime(
    session: AsyncSession,
    *,
    year: int,
    season: str,
) -> list[Anime]:
    # December premieres may belong to the following winter while keeping their actual year.
    membership = [
        Anime.info[f"{source}_season"].astext == f"{year}:{season}"
        for source in ("shikimori", "aniliberty", "anilist", "jikan")
    ]
    stmt = (
        select(Anime)
        .where(
            Anime.year.in_([year - 1, year] if season == "winter" else [year]),
            or_((Anime.year == year) & (Anime.season == season), *membership),
        )
        .order_by(*_rating_order(), Anime.id)
    )
    return list((await session.scalars(stmt)).all())


async def get_source_states(session: AsyncSession) -> list[SourceState]:
    stmt = select(SourceState).where(SourceState.source.in_(ALL_SOURCES)).order_by(SourceState.source)
    return list((await session.scalars(stmt)).all())


async def get_source_state(session: AsyncSession, source: str) -> SourceState | None:
    return await session.get(SourceState, source)


__all__: Iterable[str] = (
    "CATALOG_SORTS",
    "catalog_anime",
    "catalog_filters",
    "get_anime",
    "get_anime_by_external",
    "get_episode",
    "get_episodes",
    "get_external_ids",
    "get_schedule",
    "get_source_state",
    "get_source_states",
    "get_streams",
    "get_titles",
    "get_translations",
    "get_updates",
    "random_anime",
    "search_anime",
    "season_anime",
)
