from datetime import timedelta

import httpx

from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId
from app.ingestion.profiles import from_anilist, save_profile
from app.workers.enrichment import shiki_batch
from app.workers.profile_archive import parse


async def test_profiles(app, client):
    factory = app.state.session_factory
    async with factory.begin() as s:
        s.add_all([Anime(title_ru="Пример", description="Оригинал"), Anime(title_ru="Пример")])
        await s.flush()
        s.add(AnimeExternalId(anime_id=1, source="shikimori", external_id="12"))

    def respond(request):
        return httpx.Response(
            200,
            json={
                "data": {
                    "animes": [
                        {
                            "id": "12",
                            "malId": "123",
                            "description": "Другое",
                            "duration": 24,
                            "studios": [{"name": "Test"}],
                        }
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        assert await shiki_batch(factory, c)
        assert not await shiki_batch(factory, c)
    async with factory.begin() as s:
        assert not await save_profile(s, 2, "anilist", {"year": 2000}, {"mal": "123"})
        assert not await save_profile(
            s, 1, "shikimori", {"description": "Old"}, fetched_at=utcnow() - timedelta(days=2)
        )
        assert await save_profile(
            s,
            1,
            "anilist",
            from_anilist({"source": "MANGA", "description": "<b>Story</b>", "secret": "private"}),
            {"mal": "123"},
        )
        anime = await s.get(Anime, 1)
        assert anime.description == "Оригинал"
        assert anime.episode_duration == 24
        assert anime.studios == ["Test"]
        assert (await s.get(Anime, 2)).year is None
    res = await client.get("/api/v2/anime/1/metadata")
    assert res.status_code == 200
    assert "private" not in res.text
    sources = res.json()["sources"]
    assert sources["shikimori"]["data"]["description"] == "Другое"
    item = (await client.post("/api/v2/anime/batch", json={"ids": [1]})).json()["items"][0]
    assert item["source_material"] == "MANGA"
    assert item["descriptions_by_source"]["anilist"] == "Story"


def test_archive():
    html = '<script type="application/ld+json">{"@type":"Movie","name":"Test","token":"private"}</script>'
    rows = list(parse("animego", html, "https://animego.me/anime/movie-123"))
    assert rows[0][1]["title_ru"] == "Test"
    assert "private" not in str(rows)
