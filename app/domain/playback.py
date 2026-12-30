"""Resolve playback across separate catalogue entries without moving their data."""

from sqlalchemy import func, literal, or_, select

from app.domain.models import Anime, AnimeExternalId, Episode, VideoSource


def _title(value):
    # "Title [ТВ-2]" / "Title Season 2" / "Title 2".
    # Keep the expression identical to the index even with a generic plan.
    return func.regexp_replace(
        func.lower(value),
        literal(r" (?:\[тв-([0-9]+)\]|season ([0-9]+))$", literal_execute=True),
        literal(r" \1\2", literal_execute=True),
    )


async def playback_ids(session, anime):
    """Only pair one AnimeGO release with one unambiguous catalogue counterpart."""
    own = [anime.id]
    titles = [
        _title(column) == _title(value)
        for column, value in ((Anime.title_ru, anime.title_ru), (Anime.title_en, anime.title_en))
        if value and value.strip()
    ]
    if not anime.year or not titles:
        return own
    candidates = list(await session.scalars(select(Anime.id).where(Anime.year == anime.year, or_(*titles)).limit(3)))
    if len(candidates) != 2 or anime.id not in candidates:
        return own
    other = next(i for i in candidates if i != anime.id)
    sources = {anime.id: set(), other: set()}
    for key, source in await session.execute(
        select(AnimeExternalId.anime_id, AnimeExternalId.source).where(AnimeExternalId.anime_id.in_(candidates))
    ):
        sources[key].add(source)
    for left, right in ((anime.id, other), (other, anime.id)):
        if (
            sources[left] == {"animego"}
            and "animego" not in sources[right]
            and sources[right] & {"shikimori", "kodik", "aniliberty"}
        ):
            return [anime.id, other]
    return own


async def playback_seasons(session, ids, season):
    # AnimeGO and AniLiberty number episodes within a release. Kodik may
    # instead assign the whole release to a single franchise season.
    if season == 0:
        return [0]
    seasons = list(
        await session.scalars(
            select(Episode.season)
            .join(VideoSource, VideoSource.episode_id == Episode.id)
            .where(VideoSource.anime_id.in_(ids), VideoSource.source == "kodik", Episode.season > 0)
            .distinct()
            .limit(2)
        )
    )
    if len(seasons) == 1 and seasons[0] > 1 and season in (1, seasons[0]):
        return [1, seasons[0]]
    return [season]
