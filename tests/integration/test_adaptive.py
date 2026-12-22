from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.domain.adaptive import ARCHIVE, DAILY, interval
from app.domain.freshness import utcnow
from app.domain.models import Anime, DataFreshness, Job
from app.ingestion.mirror import set_anime_freshness
from app.workers.periodic import schedule_due


async def test_archive_served_after_two_years_only_on_demand(app, client, seeded):
    anime_id = seeded["anime1"]
    now = utcnow()
    factory = app.state.session_factory
    async with factory.begin() as session:
        await session.execute(update(Anime).where(Anime.id == anime_id).values(year=2001))
        for source in ("shikimori", "aniliberty"):
            await set_anime_freshness(session, anime_id=anime_id, source=source, now=now - timedelta(days=730))
        await schedule_due(session, app.state.settings, {}, 1)
        jobs = list(await session.scalars(select(Job).where(Job.kind == "sync_anime")))
        assert all(j.payload["anime_id"] != anime_id for j in jobs)
        assert any(j.payload["anime_id"] == seeded["anime2"] for j in jobs)

    for suffix in ("", "/episodes", "/translations"):
        response = await client.get(f"/api/v2/anime/{anime_id}{suffix}")
        assert response.status_code == 200
        assert response.json()["meta"]["stale"]
        assert response.json()["meta"]["job_id"]
    async with factory() as session:
        jobs = [
            j
            for j in await session.scalars(select(Job).where(Job.kind == "sync_anime"))
            if j.payload["anime_id"] == anime_id
        ]
        assert sorted(j.source for j in jobs) == ["aniliberty", "shikimori"]


async def test_archive_three_distinct_days(app, client, seeded, test_redis_url):
    if not test_redis_url:
        pytest.skip("Redis required")
    anime_id = seeded["anime1"]
    day = utcnow().date().toordinal()
    cache = app.state.cache
    for d in (day - 9, day - 2, day - 2, day - 2):
        assert not await cache.popular_archive(anime_id, d)
    async with app.state.session_factory.begin() as session:
        await set_anime_freshness(session, anime_id=anime_id, source="shikimori", now=utcnow() - timedelta(days=2))
    url = "/api/v2/anime/by-external/shikimori/52991"
    result = await client.get(url)
    assert result.json()["meta"]["freshness"] == "fresh"
    assert await cache.popular_archive(anime_id, day - 1)
    result = await client.get(url)
    assert result.json()["meta"]["freshness"] == "stale"
    assert not await cache.popular_archive(anime_id, day + 7)


async def test_intervals_and_worker(app, seeded):
    now = utcnow()
    async with app.state.session_factory.begin() as session:
        anime = await session.get(Anime, seeded["anime1"])
        anime.year = 2001
        for status, expected in (
            ("ongoing", timedelta(minutes=25)),
            ("anons", timedelta(hours=6)),
            ("released", ARCHIVE),
        ):
            anime.status = status
            await set_anime_freshness(session, anime_id=anime.id, source="aniliberty", now=now)
            row = await session.scalar(
                select(DataFreshness)
                .where(
                    DataFreshness.entity_key == str(anime.id),
                    DataFreshness.entity_type == "anime",
                    DataFreshness.source == "aniliberty",
                )
                .execution_options(populate_existing=True)
            )
            assert row.fresh_until == now + expected
        anime.released_on = now.date() - timedelta(days=90)
        assert interval(anime, now.date()) == DAILY
        anime.released_on -= timedelta(days=1)
        assert interval(anime, now.date()) == ARCHIVE


async def test_refresh_only_overdue_source(app, client, seeded):
    anime_id = seeded["anime1"]
    async with app.state.session_factory.begin() as session:
        await set_anime_freshness(session, anime_id=anime_id, source="aniliberty", now=utcnow() - timedelta(days=8))
    response = await client.get("/api/v2/anime/by-external/shikimori/52991")
    assert response.status_code == 200
    assert response.json()["meta"]["freshness"] == "stale"
    async with app.state.session_factory() as session:
        jobs = list(await session.scalars(select(Job).where(Job.kind == "sync_anime")))
        assert [j.source for j in jobs] == ["aniliberty"]
