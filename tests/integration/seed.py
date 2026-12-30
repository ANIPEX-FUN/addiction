from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.freshness import utcnow
from app.domain.models import (
    Anime,
    AnimeExternalId,
    AnimeTitle,
    DataFreshness,
    Episode,
    ScheduleEntry,
    Translation,
    UpdateEntry,
    VideoSource,
)
from app.domain.season import current_season


async def seed_mirror(factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    now = utcnow()
    season_year, season_name = current_season(now)

    async with factory() as session:
        anime1 = Anime(
            slug="frieren",
            title_ru="Провожающая в последний путь Фрирен",
            title_en="Sousou no Frieren",
            title_jp="葬送のフリーレン",
            kind="tv",
            status="finished",
            year=2023,
            season="autumn",
            episodes_total=28,
            episode_duration=24,
            score=Decimal("9.10"),
            description="Эльфийка-магичка вспоминает путешествие.",
            poster_url="https://cdn.example.invalid/frieren.jpg",
            genres=["Adventure", "Drama", "Fantasy"],
            studios=["Madhouse"],
        )
        anime2 = Anime(
            slug=None,
            title_ru="Устаревшее аниме",
            title_en="Stale Show",
            kind="movie",
            status="ongoing",
            year=season_year,
            season=season_name,
            episodes_total=1,
            score=Decimal("7.50"),
            genres=["Action"],
            studios=["Studio X"],
        )
        anime3 = Anime(
            slug=None,
            title_ru="Протухшее аниме",
            title_en="Expired Show",
            kind="tv",
            status="released",
            year=2020,
            released_on=now.date() - timedelta(days=5),
            season="winter",
            episodes_total=12,
            score=Decimal("6.00"),
            genres=["Comedy"],
            studios=["Old Studio"],
        )
        anime4 = Anime(
            slug=None,
            title_ru="Сезонное аниме",
            title_en="Season Show",
            kind="tv",
            status="ongoing",
            year=season_year,
            season=season_name,
            episodes_total=12,
            score=Decimal("8.20"),
            genres=["Drama"],
            studios=["Season Studio"],
        )
        session.add_all([anime1, anime2, anime3, anime4])
        await session.flush()

        session.add_all(
            [
                AnimeExternalId(
                    anime_id=anime1.id,
                    source="shikimori",
                    external_id="52991",
                    id_type="shikimori",
                    url="https://shikimori.one/animes/52991",
                ),
                AnimeExternalId(
                    anime_id=anime1.id, source="aniliberty", external_id="1234", id_type="source"
                ),
                AnimeExternalId(
                    anime_id=anime2.id, source="shikimori", external_id="60000", id_type="shikimori"
                ),
                AnimeExternalId(
                    anime_id=anime3.id, source="shikimori", external_id="60001", id_type="shikimori"
                ),
                AnimeTitle(
                    anime_id=anime1.id,
                    title="Провожающая в последний путь Фрирен",
                    lang="ru",
                    kind="main",
                ),
                AnimeTitle(
                    anime_id=anime1.id, title="Sousou no Frieren", lang="en", kind="synonym"
                ),
                AnimeTitle(anime_id=anime4.id, title="Сезонное аниме", lang="ru", kind="main"),
            ]
        )

        ep1 = Episode(
            anime_id=anime1.id,
            season=1,
            number=1,
            title="Серия 1",
            air_date=date(2023, 9, 29),
            is_released=True,
        )
        ep2 = Episode(
            anime_id=anime1.id,
            season=1,
            number=2,
            title="Серия 2",
            air_date=date(2023, 10, 6),
            is_released=True,
        )
        ep3 = Episode(
            anime_id=anime1.id,
            season=1,
            number=3,
            title="Серия 3",
            air_date=date(2023, 10, 13),
            is_released=True,
        )
        session.add_all([ep1, ep2, ep3])
        await session.flush()

        tr1 = Translation(
            anime_id=anime1.id,
            source="kodik",
            translation_id="tr-1",
            name="AniLibria",
            type="voice",
            player="kodik",
            series_from=1,
            series_to=28,
        )
        session.add(tr1)
        await session.flush()

        session.add_all(
            [
                VideoSource(
                    anime_id=anime1.id,
                    episode_id=ep1.id,
                    translation_id=tr1.id,
                    source="kodik",
                    kind="embed",
                    quality=None,
                    url="https://kodik.example.invalid/embed/abc",
                    headers={},
                    stream_key="kodik:embed:tr-1:1",
                    state="ready",
                ),
                VideoSource(
                    anime_id=anime1.id,
                    episode_id=ep1.id,
                    translation_id=tr1.id,
                    source="kodik",
                    kind="hls",
                    quality=1080,
                    url="https://cdn.example.invalid/master.m3u8?sig=1",
                    headers={"Referer": "https://kodik.example.invalid/"},
                    stream_key="kodik:hls:tr-1:1:1080",
                    resolved_at=now,
                    expires_at=now + timedelta(hours=1),
                    state="ready",
                ),
                VideoSource(
                    anime_id=anime1.id,
                    episode_id=ep1.id,
                    translation_id=tr1.id,
                    source="kodik",
                    kind="hls",
                    quality=720,
                    url="https://cdn.example.invalid/old.m3u8",
                    headers={},
                    stream_key="kodik:hls:tr-1:1:720",
                    resolved_at=now - timedelta(hours=5),
                    expires_at=now - timedelta(hours=1),
                    state="ready",
                ),
                VideoSource(
                    anime_id=anime1.id,
                    episode_id=ep1.id,
                    translation_id=tr1.id,
                    source="kodik",
                    kind="mp4",
                    quality=480,
                    url="https://cdn.example.invalid/bad.mp4",
                    headers={},
                    stream_key="kodik:mp4:tr-1:1:480",
                    state="failed",
                ),
                VideoSource(
                    anime_id=anime1.id,
                    episode_id=ep3.id,
                    translation_id=tr1.id,
                    source="kodik",
                    kind="embed",
                    quality=None,
                    url="https://kodik.example.invalid/embed/xyz",
                    headers={},
                    stream_key="kodik:embed:tr-1:3",
                    state="ready",
                ),
            ]
        )

        fresh_until = now + timedelta(hours=1)
        stale_until = now + timedelta(days=2)
        session.add_all(
            [
                DataFreshness(
                    entity_type="anime",
                    entity_key=str(anime1.id),
                    source="shikimori",
                    fetched_at=now - timedelta(minutes=5),
                    fresh_until=fresh_until,
                    stale_until=stale_until,
                ),
                DataFreshness(
                    entity_type="anime",
                    entity_key=str(anime2.id),
                    source="shikimori",
                    fetched_at=now - timedelta(hours=2),
                    fresh_until=now - timedelta(hours=1),
                    stale_until=now + timedelta(days=1),
                ),
                DataFreshness(
                    entity_type="anime",
                    entity_key=str(anime3.id),
                    source="shikimori",
                    fetched_at=now - timedelta(days=3),
                    fresh_until=now - timedelta(days=2),
                    stale_until=now - timedelta(days=1),
                ),
                DataFreshness(
                    entity_type="episodes",
                    entity_key=str(anime1.id),
                    source="shikimori",
                    fetched_at=now - timedelta(minutes=5),
                    fresh_until=fresh_until,
                    stale_until=stale_until,
                ),
                DataFreshness(
                    entity_type="translations",
                    entity_key=str(anime1.id),
                    source="shikimori",
                    fetched_at=now - timedelta(minutes=5),
                    fresh_until=fresh_until,
                    stale_until=stale_until,
                ),
                DataFreshness(
                    entity_type="schedule",
                    entity_key="all",
                    source="shikimori",
                    fetched_at=now - timedelta(minutes=5),
                    fresh_until=fresh_until,
                    stale_until=stale_until,
                ),
                DataFreshness(
                    entity_type="updates",
                    entity_key="all",
                    source="shikimori",
                    fetched_at=now - timedelta(minutes=5),
                    fresh_until=fresh_until,
                    stale_until=stale_until,
                ),
                DataFreshness(
                    entity_type="season",
                    entity_key=f"{season_year}:{season_name}",
                    source="shikimori",
                    fetched_at=now - timedelta(minutes=5),
                    fresh_until=fresh_until,
                    stale_until=stale_until,
                ),
            ]
        )

        session.add(
            ScheduleEntry(
                anime_id=anime1.id,
                source="shikimori",
                external_id="52991",
                title="Фрирен серия 12",
                air_at=now + timedelta(hours=1),
                episode_number=12,
            )
        )
        session.add(
            UpdateEntry(
                anime_id=anime1.id,
                source="shikimori",
                external_id="upd-1",
                kind="episode",
                title="Вышла серия 12",
                url="https://shikimori.one/animes/52991",
                published_at=now - timedelta(hours=1),
            )
        )

        await session.commit()

    return {
        "now": now,
        "anime1": anime1.id,
        "anime2": anime2.id,
        "anime3": anime3.id,
        "anime4": anime4.id,
        "ep1": ep1.id,
        "ep2": ep2.id,
        "ep3": ep3.id,
        "translation1": tr1.id,
        "season_year": season_year,
        "season_name": season_name,
    }
