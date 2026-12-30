from datetime import timedelta

import httpx
from sqlalchemy import select

from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId, Job, ScheduleEntry, SourceState
from app.domain.season import current_season
from app.ingestion.resilience import reset_runtimes
from app.workers.handlers import DEFAULT_HANDLERS, register_default_handlers
from app.workers.registry import WorkerContext


async def test_season_import_and_premieres(app, client):
    register_default_handlers()
    reset_runtimes()
    factory = app.state.session_factory
    year, season = current_season()
    async with factory.begin() as session:
        session.add_all([SourceState(source=s, burst=10) for s in ("anilist", "jikan")])
        existing = Anime(title_en="Curated", year=year, season=season, status="anons")
        session.add(existing)
        await session.flush()
        session.add(AnimeExternalId(source="shikimori", external_id="100", anime_id=existing.id))
        session.add_all(Anime(title_en=f"Series {i}", year=year, season=season, status="ongoing") for i in range(100))
        session.add(
            ScheduleEntry(
                source="anilist",
                external_id="1",
                anime_id=existing.id,
                episode_number=1,
                air_at=utcnow() + timedelta(days=12),
            )
        )

    def respond(request):
        if request.method == "POST":
            media = [
                {"id": 1, "idMal": 100, "title": {"romaji": "Original"}},
                {"id": 2, "idMal": 101, "title": {"romaji": "New"}, "status": "NOT_YET_RELEASED"},
            ]
            return httpx.Response(200, json={"data": {"Page": {"media": media, "pageInfo": {"hasNextPage": False}}}})
        return httpx.Response(
            200, json={"data": [{"mal_id": 101, "title": "New"}], "pagination": {"has_next_page": False}}
        )

    for source in ("anilist", "jikan"):
        ctx = WorkerContext(app.state.settings, source, "test", app.state.engine, factory, httpx.MockTransport(respond))
        await DEFAULT_HANDLERS[source]["sync_season"](
            ctx, Job(source=source, kind="sync_season", payload={"year": year, "season": season})
        )
    async with factory() as session:
        assert len(set(await session.scalars(select(AnimeExternalId.anime_id)))) == 2
    body = (await client.get("/api/v2/season/current")).json()
    assert len(body["items"]) == 102
    assert set(body["meta"]["sources"]) == {"anilist", "jikan"}
    assert any(a["title_en"] == "Curated" for a in body["items"])
    assert [a["title_en"] for a in body["unscheduled"]] == ["New"]
    schedule = (await client.get("/api/v2/schedule")).json()
    assert len(schedule["items"]) == 1
