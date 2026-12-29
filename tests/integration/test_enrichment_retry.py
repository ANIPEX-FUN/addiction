import json
from types import SimpleNamespace

import httpx
from sqlalchemy import select

from app.domain.models import Anime, AnimeExternalId, AnimeSection, AnimeTitle, SourceState
from app.workers.enrichment import batch
from app.workers.profile_lookup import lookup_one


async def test_direct_and_unresolved(app):
    factory = app.state.session_factory
    async with factory.begin() as s:
        s.add_all([Anime(title_en="Confirmed"), Anime(title_en="Missing")])
        await s.flush()
        s.add(AnimeExternalId(anime_id=1, source="anilist", external_id="15"))
        s.add(AnimeExternalId(anime_id=2, source="mal", external_id="22"))

    def respond(req):
        query = json.loads(req.content)
        rows = []
        if "id_in:" in query["query"]:
            assert query["variables"]["ids"] == [15]
            rows = [{"id": 15, "idMal": None, "status": "FINISHED", "tags": [{"name": "Travel"}]}]
        return httpx.Response(200, json={"data": {"Page": {"media": rows}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        assert await batch(factory, c, "")
        assert not await batch(factory, c, "")
    async with factory() as s:
        assert (await s.get(Anime, 1)).status == "released"
        assert (await s.get(AnimeSection, (1, "profile:anilist"))).data["tags"] == ["Travel"]
        assert not await s.get(AnimeSection, (2, "profile:anilist"))
        info = (await s.get(Anime, 2)).info
        assert "enrichment_retry" in info and "enrichment_v2" not in info


async def test_alias_search_and_retry(app, monkeypatch):
    factory = app.state.session_factory
    async with factory.begin() as s:
        s.add(SourceState(source="anilist", enabled=True, rate_limit_rps=1, concurrency=1, burst=1))
        s.add(Anime(title_en="Primary", year=2020, kind="tv", episodes_total=12))
        await s.flush()
        s.add(AnimeTitle(anime_id=1, title="Alternate"))
    ctx = SimpleNamespace(source="anilist", session_factory=factory, settings=SimpleNamespace(anilib_token=""))

    async def fetch(client, source, name, token):
        if name == "Primary":
            return []
        assert name == "Alternate"
        return [
            dict(
                id=10,
                title={"romaji": name},
                startDate={"year": 2020},
                format="TV",
                episodes=12,
                status="FINISHED",
                tags=[{"name": "Adventure"}],
            )
        ]

    monkeypatch.setattr("app.workers.profile_lookup.fetch", fetch)
    await lookup_one(ctx, None, {"anilist": 0})
    async with factory.begin() as s:
        assert not await s.scalar(select(AnimeSection))
        a = await s.get(Anime, 1)
        assert a.info["lookup_retry_anilist"]
        a.info = {"anilist_attempt": 1}
    await lookup_one(ctx, None, {"anilist": 0})
    async with factory() as s:
        assert (await s.get(Anime, 1)).status == "released"
        assert (await s.scalar(select(AnimeSection))).data["tags"] == ["Adventure"]
