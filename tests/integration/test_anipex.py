from datetime import date

import httpx
from sqlalchemy import event, select, update

from app.domain.models import Anime, AnimeExternalId, Job, RawSnapshot, Translation
from app.ingestion.adapters.aniliberty import liberty_info
from app.ingestion.adapters.kodik import kodik_info
from app.ingestion.adapters.shikimori import shiki_info
from app.ingestion.mirror import merge_info
from app.workers.handlers import DEFAULT_HANDLERS, register_default_handlers
from app.workers.registry import WorkerContext


async def test_label_aliases(app, client):
    async with app.state.session_factory.begin() as session:
        for index, names in enumerate([["AniLibria.TV Old", "AniLiberty"], ["AniLibria", "Dream Cast", "DreamCast"]]):
            anime = Anime(genres=["cgdct", "CGDCT", "Реинкарнация" if index else "Исэкай"])
            session.add(anime)
            await session.flush()
            for i, name in enumerate(names):
                session.add(Translation(anime_id=anime.id, source=str(i), name=name, translation_id=str(i)))
    directory = (await client.get("/api/v2/translations", params={"q": "anilibria.tv old"})).json()
    assert directory["total"] == 1
    assert directory["items"][0]["anime_count"] == 2
    assert (await client.get("/api/v2/translations?q=dreamcast")).json()["total"] == 1
    for alias in ("AniLiberty (AniLibria)", "AniLibria.TV", "AniLiberty"):
        params = {"genres": "Исэкай,CGDCT", "translation": alias}
        result = (await client.get("/api/v2/catalog", params=params)).json()
        assert result["total"] == 2
        assert all(item["genres"] == ["CGDCT", "Исэкай"] for item in result["items"])
    assert (await client.get("/api/v2/catalog", params={"exclude_genres": "Реинкарнация"})).json()["total"] == 0


async def test_list_batch_and_filters(app, client, seeded):
    anime_id = seeded["anime1"]
    async with app.state.session_factory.begin() as session:
        await session.execute(
            update(Anime)
            .where(Anime.id == anime_id)
            .values(
                released_on=date(2024, 3, 22), info={"rating": "pg_13", "country": "Япония", "score_shikimori": "9.10"}
            )
        )
        for i in range(48):
            a = Anime(title_ru=f"Other {i}")
            session.add(a)
            await session.flush()
            session.add(AnimeExternalId(anime_id=a.id, source="shikimori", external_id=str(900000 + i)))
    queries = []

    def record(conn, cursor, statement, *args):
        if statement.startswith("SELECT"):
            queries.append(statement)

    engine = app.state.engine.sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        data = (await client.get("/api/v2/catalog?limit=48")).json()
        assert len(data["items"]) == 48
        assert len(queries) == 3
        assert all("external_ids" in item for item in data["items"])
    finally:
        event.remove(engine, "before_cursor_execute", record)
    search = (await client.get("/api/v2/search?q=Frieren")).json()["items"][0]
    assert len(search["external_ids"]) == 2
    assert search["episodes_aired"] == 28
    ids = [seeded["anime2"], anime_id, anime_id, 9999999]
    batch = (await client.post("/api/v2/anime/batch", json={"ids": ids})).json()
    assert [a["id"] for a in batch["items"]] == ids[:2]
    assert batch["items"][1]["released_on"] == "2024-03-22"
    assert batch["missing_ids"] == [9999999]
    assert batch["items"][1]["scores_by_source"] == {"shikimori": 9.1}
    params = dict(
        status="finished",
        rating="PG_13",
        country="Япония",
        score_min=9,
        score_max=10,
        episodes_min=20,
        episodes_max=28,
        studio="madhouse",
        translation="anilibria",
        has_video=True,
        exclude_genres="Comedy",
    )
    assert (await client.get("/api/v2/catalog", params=params)).json()["total"] == 1
    for key, value in (("exclude_genres", "Drama"), ("has_video", False), ("episodes_min", 29)):
        result = await client.get("/api/v2/catalog", params={**params, key: value})
        assert result.status_code == 400 if key == "episodes_min" else result.json()["total"] == 0
    assert (await client.get("/api/v2/translations?q=anilib")).json()["items"][0]["name"] == "AniLiberty (AniLibria)"
    episodes = (await client.get(f"/api/v2/anime/{anime_id}/episodes")).json()["items"]
    assert episodes[0]["available_translations"][0]["name"] == "AniLiberty (AniLibria)"


async def test_section_queue_and_cast(app, client, seeded):
    aid = seeded["anime1"]
    factory = app.state.session_factory
    async with factory.begin() as session:
        session.add(AnimeExternalId(anime_id=aid, source="mal", external_id="52991"))

    def respond(req):
        if req.url.host == "jikan":
            assert req.url.path == "/v4/anime/52991"
            return httpx.Response(200, json={"data": {"mal_id": 52991, "score": 9.21, "scored_by": 300}})
        if req.method == "POST":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "Media": {
                            "id": 154587,
                            "averageScore": 90,
                            "stats": {"scoreDistribution": [{"amount": 70}, {"amount": 30}]},
                            "characters": {
                                "edges": [
                                    {
                                        "role": "MAIN",
                                        "node": {"id": 1, "name": {"full": "Fern"}},
                                        "voiceActors": [{"id": 2, "name": {"full": "Voice"}}],
                                    }
                                ]
                            },
                        }
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "nodes": [{"id": 2, "year": 2000}, {"id": 52991, "year": 2023}],
                "links": [{"source_id": 52991, "target_id": 2, "relation": "sequel"}],
            },
        )

    ctx = WorkerContext(
        app.state.settings, "shikimori", "fixture", app.state.engine, factory, httpx.MockTransport(respond)
    )
    base = f"/api/v2/anime/{aid}/"
    for section in ("watch-order", "characters"):
        first = await client.get(base + section)
        assert first.status_code == 202
        async with factory() as session:
            job = await session.get(Job, first.json()["meta"]["job_id"])
        assert job.kind == "sync_section"
        await DEFAULT_HANDLERS["shikimori"][job.kind](ctx, job)
        response = await client.get(base + section)
        assert response.headers["X-Data-Freshness"] == "fresh"
        assert (
            await client.get(base + section, headers={"If-None-Match": response.headers["etag"]})
        ).status_code == 304
        result = response.json()["items"]
        if section == "watch-order":
            assert result[0]["anime_id"] == aid
            assert result[1]["anime_id"] is None
            assert (await client.get(base + "franchise")).status_code == 200
        else:
            assert result[0]["seiyuu"][0]["name"] == "Voice"
    async with factory() as session:
        await session.execute(
            update(Anime)
            .where(Anime.id == aid)
            .values(info=Anime.info.op("||")({"score_stats": [{"name": 10, "value": 20}]}))
        )
        await session.commit()
    first = (await client.get(base + "statistics")).json()
    assert first["items"][0]["score_stats"][0]["value"] == 20
    async with factory() as session:
        job = await session.get(Job, first["meta"]["job_id"])
    assert job.max_attempts == 1
    assert job.source == "jikan"
    ctx = WorkerContext(
        app.state.settings.model_copy(update={"jikan_base_url": "http://jikan:8080"}),
        "jikan",
        "fixture",
        app.state.engine,
        factory,
        httpx.MockTransport(respond),
    )
    register_default_handlers()
    await DEFAULT_HANDLERS[job.source][job.kind](ctx, job)
    stats = (await client.get(base + "statistics")).json()
    assert stats["items"][0]["scores_by_source"]["mal"] == 9.21
    assert stats["items"][0]["votes_by_source"] == {"mal": 300, "anilist": 100, "shikimori": 20}
    assert stats["items"][0]["score"] == 9.16
    assert not stats["meta"]["refresh_queued"]
    async with factory() as session:
        assert set(await session.scalars(select(RawSnapshot.source))) == {"shikimori", "anilist", "jikan"}


async def test_anipex_catalog_score(app, client, seeded):
    patches = [
        shiki_info({"score": "9", "rates_scores_stats": [{"name": 9, "value": 100}]}),
        liberty_info({"rating": {"average": 6, "votes": 50}}),
        kodik_info({"kinopoisk_rating": 8, "kinopoisk_votes": "250"}),
    ]
    async with app.state.session_factory.begin() as session:
        for key, updates in (("anime1", patches), ("anime2", reversed(patches))):
            for patch in updates:
                await merge_info(session, seeded[key], patch)
    result = (await client.get("/api/v2/catalog?score_min=8&score_max=8")).json()
    assert {item["id"] for item in result["items"]} == {seeded["anime1"], seeded["anime2"]}
    for item in result["items"]:
        assert item["score"] == 8
        assert item["votes_by_source"] == {"shikimori": 100, "aniliberty": 50, "kinopoisk": 250}
