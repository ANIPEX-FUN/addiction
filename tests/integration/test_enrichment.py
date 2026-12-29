import base64
import json

import httpx
from sqlalchemy import select

from app.domain.genres import TREE, normalize
from app.domain.models import Anime, AnimeExternalId, Job
from app.ingestion.mirror import merge_catalog
from app.workers.enrichment import batch
from app.workers.media import resolve_links
from app.workers.registry import WorkerContext


def test_taxonomy():
    assert sum(1 + len(children) for g in TREE.values() for children in g.values()) == 105
    assert normalize(["cgdct", "CGDCT", "Реинкарнация", "Isekai", "гонки", "Гонки"]) == [
        "CGDCT", "Исэкай", "Гонки"
    ]
    assert normalize(["Сёнен", "Сёнэн", "DragonS", "Тёмное фэнтези", "School", "Новый жанр"]) == [
        "Сёнэн",
        "Фэнтези",
        "Драконы",
        "Темное фэнтези",
        "Школьная жизнь",
        "Новый жанр",
    ]


async def test_sources_and_filters(app, client):
    factory = app.state.session_factory
    async with factory.begin() as s:
        s.add(Anime(title_ru="Пример", genres=["Школа"], year=2020, kind="tv"))
        await s.flush()
        s.add(AnimeExternalId(anime_id=1, source="mal", external_id="112"))
        await merge_catalog(s, 1, "kodik", ["Исекай"], "https://example.org/x96/1.jpg")

    def respond(req):
        assert json.loads(req.content)["variables"]["ids"] == [112]
        return httpx.Response(
            200,
            json={
                "data": {
                    "Page": {
                        "media": [
                            {
                                "idMal": 112,
                                "tags": [{"name": "Dragons", "rank": 90}, {"name": "Pirates", "rank": 10}],
                                "coverImage": {"extraLarge": "https://example.org/big.jpg"},
                            }
                        ]
                    }
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        assert await batch(factory, c, "")
    async with factory.begin() as s:
        await merge_catalog(s, 1, "kodik", ["Сейнен"], "https://example.org/preview/1.jpg")
        anime = await s.scalar(select(Anime))
        assert anime.poster_url == "https://example.org/big.jpg"
        assert set(anime.genres) == {"Школьная жизнь", "Фэнтези", "Драконы", "Сэйнэн"}
    assert (await client.get("/api/v2/catalog", params={"genres": "Фэнтези,Школа"})).json()["total"] == 1
    assert (await client.get("/api/v2/catalog", params={"exclude_genres": "Фэнтези"})).json()["total"] == 0
    assert "Драконы" in (await client.get("/api/v2/catalog/filters")).json()["genre_tree"]["Классические"]["Фэнтези"]


async def test_extra_providers(app, client):
    factory = app.state.session_factory
    async with factory.begin() as s:
        s.add(Anime(title_ru="Пример", year=2020, kind="tv"))
        await s.flush()
        s.add(AnimeExternalId(anime_id=1, source="shikimori", external_id="112"))

    def respond(req):
        path = req.url.path
        if req.url.host == "dreamerscast.com":
            if path == "/":
                return httpx.Response(
                    200, json={"releases": [{"russian": "Пример", "dateissue": 2020, "url": "/home/release/1-test"}]}
                )
            value = base64.b64encode(
                json.dumps(
                    {"file": [{"title": "2", "file": "https://example.org/a.m3u8 or https://example.org/a.mpd"}]}
                ).encode()
            ).decode()
            return httpx.Response(200, text='new Playerjs("#2' + value + '")')
        if req.url.host == "api-s.anixsekai.com":
            assert req.headers["User-Agent"].startswith("Anipex/")
        if req.url.host == "api.alloha.tv":
            episode = {"translation": {"6": {"translation": "Dub", "iframe": "//example.org/frame"}}}
            return httpx.Response(
                200, json={"data": {"name": "Пример", "year": "2020", "seasons": {"1": {"episodes": {"2": episode}}}}}
            )
        return httpx.Response(
            200,
            json={
                "/search/releases/0": {"releases": [{"title_ru": "Пример", "year": 2020, "id": 11}]},
                "/episode/11": {"types": [{"id": 2, "name": "Sub"}]},
                "/episode/11/2": {"sources": [{"id": 5, "name": "Test"}]},
                "/episode/11/2/5": {"episodes": [{"position": 2, "iframe": True, "url": "https://example.org/2"}]},
            }[path],
        )

    settings = app.state.settings.model_copy(update={"extra_players": True, "alloha_token": "fake"})
    ctx = WorkerContext(settings, "links", "test", app.state.engine, factory, httpx.MockTransport(respond))
    await resolve_links(ctx, Job(payload={"anime_id": 1, "number": 2}))
    items = (await client.get("/api/v2/anime/1/episodes/2/streams")).json()["items"]
    assert {x["source"] for x in items} == {"dreamcast", "anixart", "alloha"}
    assert {x["kind"] for x in items} == {"dash", "hls", "embed"}


async def test_alloha_selection_events(app, client):
    from app.domain.models import Episode, VideoSource

    async with app.state.session_factory.begin() as session:
        session.add(Anime(title_ru="Пример"))
        await session.flush()
        for season, number in [(1, 1), (1, 2), (2, 1)]:
            ep = Episode(anime_id=1, season=season, number=number)
            session.add(ep)
            await session.flush()
            for code in (10, 20):
                session.add(
                    VideoSource(
                        anime_id=1,
                        episode_id=ep.id,
                        source="animego",
                        kind="embed",
                        url=f"https://example.invalid/?season={season}&episode={number}&translation={code}",
                        stream_key=f"1:{ep.id}:{code}:animego:embed:0:alloha",
                    )
                )
    url = "/api/v2/anime/1/players/alloha"
    res = await client.get(url)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert res.json()["available_episodes"] == {"1": [1, 2], "2": [1]}
    assert [i["translation"] for i in res.json()["items"]] == [10, 20]
    response = await client.post(url + "/events", json={"event": "sp_translation", "translation": 20})
    assert len(response.json()["items"]) == 1
    assert response.json()["items"][0]["translation"] == 20
    response = await client.post(url + "/events?translation=20", json={"event": "sp_episode", "episode": 2})
    assert response.json()["selection"] == {"episode": 2, "season": 1, "translation": 20}
    response = await client.post(url + "/events?episode=2&translation=20", json={"event": "sp_season", "season": 2})
    assert response.json()["selection"] == {"episode": 1, "season": 2, "translation": None}
    assert (await client.post(url + "/events", json={"event": "sp_episode", "season": 3})).status_code == 422
    assert (await client.get(url + "?episode=0")).status_code == 422
    assert (await client.get(url + "?episode=3")).status_code == 202
    assert len((await client.get("/api/v2/anime/1/episodes/1/streams?source=alloha")).json()["items"]) == 2


async def test_animedia_lookup_with_direct_and_embed(app, client):
    factory = app.state.session_factory
    async with factory.begin() as session:
        session.add(Anime(title_ru="Example", year=2020, kind="tv"))
        await session.flush()
        session.add(AnimeExternalId(anime_id=1, source="shikimori", external_id="123"))

    def respond(req):
        pages = {
            "/index.php": '<div class="poster__desc"><a href="https://amd.online/12-example.html">Example</a></div>',
            "/12-example.html": '<div class="amd-meta"><a>2020</a></div><a data-vid="2" data-vlnk="https://aser.pro/vod/42">2</a>',
            "/vod/42": 'new Playerjs({file: "https://aser.pro/content/stream/test/index.m3u8"})',
        }
        return httpx.Response(200, text=pages[req.url.path])

    settings = app.state.settings.model_copy(update={"extra_players": True})
    ctx = WorkerContext(settings, "links", "test", app.state.engine, factory, httpx.MockTransport(respond))
    await resolve_links(ctx, Job(payload={"anime_id": 1, "number": 2, "source": "animedia"}))
    response = await client.get("/api/v2/anime/1/episodes/2/streams?source=animedia")
    assert response.status_code == 200
    items = response.json()["items"]
    assert {v["kind"] for v in items} == {"hls", "embed"}
    assert next(v for v in items if v["kind"] == "hls")["headers"]["Referer"] == "https://aser.pro/"
